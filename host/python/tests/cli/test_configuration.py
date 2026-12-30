# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import json

import pytest

from openhidbus.cli import app, configuration
from tests.cli.fakes import FakeAdapter
from tests.i2c.fakes import FakeI2cChannel
from tests.spi.fakes import FakeSpiChannel


def _config(tmp_path, contents):
    path = tmp_path / "board.json"
    path.write_text(contents if isinstance(contents, str) else json.dumps(contents))
    return str(path)


def test_saved_i2c_settings_require_board_confirmation_and_reach_channel(
    tmp_path, monkeypatch, capsys
):
    config = _config(
        tmp_path,
        {
            "version": 1,
            "device": "adapter",
            "i2c": {"0": {"rate_hz": 400000}},
        },
    )
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    opened = []
    rates = []
    monkeypatch.setattr(
        app,
        "open_adapter",
        lambda selector, **kwargs: opened.append(selector) or adapter,
    )
    monkeypatch.setattr(
        app,
        "open_i2c_channel",
        lambda selected, index, *, rate_hz: rates.append(rate_hz) or selected.i2c_channel(index),
    )
    args = ["i2cget", "--config", config, "-y", "0", "0x50"]
    assert app.main(args) == 1
    assert "--confirm-board" in capsys.readouterr().err
    assert opened == []
    assert app.main(["i2cget", "--config", config, "--confirm-board", "-y", "0", "0x50"]) == 0
    assert opened == [None]
    assert rates == [400000]
    assert len(channel.calls) == 1


def test_cli_rate_overrides_saved_rate_without_using_board_settings(tmp_path, monkeypatch):
    config = _config(
        tmp_path,
        {
            "version": 1,
            "device": "adapter",
            "i2c": {"0": {"rate_hz": 400000}},
        },
    )
    adapter = FakeAdapter(i2c=FakeI2cChannel())
    rates = []
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    monkeypatch.setattr(
        app,
        "open_i2c_channel",
        lambda selected, index, *, rate_hz: rates.append(rate_hz) or selected.i2c_channel(index),
    )
    assert (
        app.main(["i2cget", "--config", config, "--i2c-rate-hz", "100000", "-y", "0", "0x50"]) == 0
    )
    assert rates == [100000]


def test_saved_spi_settings_require_confirmation_and_must_match_cli(tmp_path, monkeypatch):
    config = _config(
        tmp_path,
        {
            "version": 1,
            "device": "adapter",
            "spi": {"0": {"polarity_mask": 0, "external_selects": "none"}},
        },
    )
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    args = [
        "spidev_test",
        "-y",
        "--config",
        config,
        "--confirm-board",
        "--channel",
        "0",
        "--cs",
        "0",
        "-s",
        "500000",
        "-p",
        "x",
    ]
    assert app.main(args) == 0
    assert len(channel.calls) == 1
    channel.calls.clear()
    assert app.main([*args, "--spi-cs-polarity-mask", "1"]) == 1
    assert channel.calls == []


def test_saved_path_does_not_select_an_adapter(tmp_path, monkeypatch):
    config = _config(tmp_path, {"version": 1, "device": "adapter"})
    opened = []

    def open_adapter(selector, **kwargs):
        opened.append(selector)
        raise ValueError("multiple OHBP adapters")

    monkeypatch.setattr(app, "open_adapter", open_adapter)
    assert (
        app.main(["i2cget", "--config", config, "--i2c-rate-hz", "100000", "-y", "0", "0x50"]) == 1
    )
    assert opened == [None]


def test_configured_path_must_match_selected_candidate_before_output(tmp_path, monkeypatch):
    config = _config(
        tmp_path,
        {
            "version": 1,
            "device": "other",
            "i2c": {"0": {"rate_hz": 100000}},
        },
    )
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    assert app.main(["i2cget", "--config", config, "--confirm-board", "-y", "0", "0x50"]) == 1
    assert channel.calls == []
    assert adapter.closed == 1


def test_unadvertised_saved_channel_is_rejected_before_output(tmp_path, monkeypatch):
    config = _config(
        tmp_path,
        {
            "version": 1,
            "device": "adapter",
            "i2c": {"1": {"rate_hz": 100000}},
        },
    )
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    assert (
        app.main(["i2cget", "--config", config, "--i2c-rate-hz", "100000", "-y", "0", "0x50"]) == 1
    )
    assert channel.calls == []
    assert adapter.closed == 1


@pytest.mark.parametrize(
    "contents",
    [
        '{"version": 1, "version": 1}',
        '{"version": 1, "i2c": {"0": {"rate_hz": 1, "rate_hz": 2}}}',
        '{"version": true}',
        '{"version": 1, "history": "unverified"}',
        '{"version": 1, "device": "adapter", "i2c": {"01": {"rate_hz": 100000}}}',
        '{"version": 1, "device": "adapter", "i2c": {"0": {"rate_hz": true}}}',
        '{"version": 1, "i2c": {"0": {"rate_hz": 100000}}}',
        '{"version": 1, "device": "adapter", "spi": {"0": {"external_selects": "unknown"}}}',
        '{"version": 1, "unrecognized": 0}',
        '{"version": 1, "history": NaN}',
    ],
)
def test_invalid_configuration_is_rejected_before_open(contents, tmp_path, monkeypatch):
    config = _config(tmp_path, contents)
    monkeypatch.setattr(app, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    assert app.main(["i2cget", "--config", config, "-y", "0", "0x50"]) == 1


_MINIMAL = b'{"version": 1}'


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        (_MINIMAL.ljust(64 * 1024 + 1), "larger than 64 KiB"),
        (b"[" * 60_000, "nested too deeply"),
        (b"[" * 33 + b"]" * 33, "nested too deeply"),
        (b"\xff\xfe", "can't decode byte 0xff"),
    ],
    ids=["oversized", "deeply-nested", "nested-past-limit", "not-utf8"],
)
def test_unreadable_configuration_is_a_configuration_error(
    contents, message, tmp_path, monkeypatch, capsys
):
    config = tmp_path / "board.json"
    config.write_bytes(contents)
    monkeypatch.setattr(app, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    assert app.main(["i2cget", "--config", str(config), "-y", "0", "0x50"]) == 1
    error = capsys.readouterr().err
    assert error.startswith("ohbp: configuration error:")
    assert message in error


def test_brackets_in_configuration_strings_are_not_nesting(tmp_path):
    device = '\\"' + "[{" * 40
    config = tmp_path / "board.json"
    config.write_text(json.dumps({"version": 1, "device": device}))
    assert configuration._read_settings(str(config)).device == device


def test_configuration_at_the_size_limit_is_read(tmp_path, monkeypatch):
    config = tmp_path / "board.json"
    config.write_bytes(_MINIMAL.ljust(64 * 1024))
    adapter = FakeAdapter(i2c=FakeI2cChannel())
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    args = ["i2cget", "--config", str(config), "--i2c-rate-hz", "100000", "-y", "0", "0x50"]
    assert app.main(args) == 0


@pytest.mark.parametrize(
    "options",
    [
        ["--i2c-rate-hz", "100000", "--i2c-rate-hz", "400000"],
        ["-y", "-y"],
    ],
)
def test_repeated_scalar_options_are_parser_errors(options, monkeypatch):
    monkeypatch.setattr(app, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    with pytest.raises(SystemExit) as exc:
        app.main(["i2cget", *options, "0", "0x50"])
    assert exc.value.code == 2
