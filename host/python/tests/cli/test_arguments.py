import pytest

from openhidbus import DeviceError
from openhidbus.cli.app import main
from openhidbus.cli.arguments import _parser
from tests.backends.fakes import install_fake_hid
from tests.cli.fakes import FakeAdapter
from tests.i2c.fakes import FakeI2cChannel
from tests.spi.fakes import FakeSpiChannel


@pytest.mark.parametrize("family", ["i2c", "spi"])
def test_cli_rejects_removed_legacy_commands(family):
    with pytest.raises(SystemExit) as exc:
        main([family, "--help"])
    assert exc.value.code == 2


def test_cli_rejects_removed_backend_factory_option():
    with pytest.raises(SystemExit) as exc:
        main([
            "i2cget", "--backend", "module:factory", "--device", "d",
            "-y", "0", "0x50",
        ])
    assert exc.value.code == 2


def test_i2c_tool_accepts_unique_adapter_default():
    args = _parser().parse_args([
        "i2cget", "--history", "unverified", "--i2c-rate-hz", "100000",
        "-y", "0", "0x50", "0x10",
    ])
    assert args.device is None


@pytest.mark.parametrize("command", ["i2cget", "i2cdetect", "spidev_test"])
def test_bus_help_explains_explicit_reset(command, capsys):
    with pytest.raises(SystemExit) as exc:
        main([command, "--help"])

    assert exc.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "USB reset is unavailable" in help_text
    assert "session history is unverified" in help_text
    assert "--reset-usb-on-start" in help_text


@pytest.mark.parametrize("arguments", [
    ["i2cget", "--i2c-rate-hz", "100000", "-y", "0", "0x50"],
    ["i2cset", "--i2c-rate-hz", "100000", "-y", "0", "0x50", "0x10"],
    ["i2ctransfer", "--i2c-rate-hz", "100000", "-y", "0", "r1@0x50"],
    ["i2cdetect", "--i2c-rate-hz", "100000", "-y", "0", "--start-address", "0x08", "--end-address", "0x08"],
    ["spidev_test", "--channel", "0", "--cs", "0", "--spi-cs-polarity-mask", "0",
     "--no-external-selects", "0", "-s", "100000", "-p", "x"],
])
def test_bus_command_opens_without_reset(monkeypatch, capsys, arguments):
    from openhidbus.cli import app

    adapter = FakeAdapter(i2c=FakeI2cChannel(), spi=FakeSpiChannel())
    opened = []
    monkeypatch.setattr(
        app, "open_adapter",
        lambda selector, **kwargs: opened.append((selector, kwargs)) or adapter,
    )
    assert main([arguments[0], "--history", "unverified", *arguments[1:]]) == 0
    assert opened == [(None, {"unverified_bus_io": True})]
    expected_error = "clock_hz: 100000\n" if arguments[0] == "spidev_test" else ""
    error = capsys.readouterr().err
    assert "session history is unverified" in error
    assert error.endswith(expected_error)
    assert adapter.closed == 1


@pytest.mark.parametrize(("status", "name"), [
    (0x07, "BUS_BUSY"),
    (0x08, "DUPLICATE"),
    (0x13, "BUS_TIMEOUT"),
])
def test_unverified_command_reports_errors_without_retry(monkeypatch, capsys, status, name):
    from openhidbus.cli import app

    channel = FakeI2cChannel()
    channel.response = DeviceError(status, 0)
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    assert main([
        "i2cget", "--history", "unverified", "--i2c-rate-hz", "100000",
        "-y", "0", "0x50",
    ]) == 1
    error = capsys.readouterr().err
    assert "ohbp: device error:" in error
    assert f"status 0x{status:02x}" in error
    assert name in error
    assert len(channel.calls) == 1


def test_i2cdetect_defaults_to_write_probes_and_legal_address_range():
    args = _parser().parse_args([
        "i2cdetect", "--history", "unverified", "--i2c-rate-hz", "100000", "0",
    ])
    assert args.probe_mode == "write"
    assert args.start_address == 0x08
    assert args.end_address == 0x77


@pytest.mark.parametrize("command", ["i2cget", "i2cdetect", "spidev_test"])
def test_bus_commands_require_explicit_history_before_open(command, monkeypatch):
    from openhidbus.cli import app

    monkeypatch.setattr(app, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    args = {
        "i2cget": ["--i2c-rate-hz", "100000", "-y", "0", "0x50"],
        "i2cdetect": ["--i2c-rate-hz", "100000", "-y", "0"],
        "spidev_test": [
            "--channel", "0", "--cs", "0", "--spi-cs-polarity-mask", "0",
            "--no-external-selects", "0", "-s", "100000", "-p", "x",
        ],
    }
    with pytest.raises(SystemExit) as exc:
        main([command, *args[command]])
    assert exc.value.code == 2


def test_device_info_reads_capabilities_without_bus_output(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    assert main(["device", "info"]) == 0
    result = capsys.readouterr()
    assert "protocol: 1" in result.out
    assert "I2C 0" in result.out
    assert "SPI 0" in result.out
    assert "cs_count:" in result.out
    assert module.handle.output == []
    assert module.handle.closed


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        ((), "No OHBP HID interface candidates found.\n"),
        ((b"hid-a",), 'OHBP HID interface candidates:\n  "hid-a"\n'),
        (
            (b"hid-a", b"hid-b"),
            'OHBP HID interface candidates:\n  "hid-a"\n  "hid-b"\n',
        ),
    ],
)
def test_device_list_shows_selectors_without_opening_interfaces(
    monkeypatch, capsys, paths, expected
):
    module = install_fake_hid(monkeypatch, paths)

    assert main(["device", "list"]) == 0
    result = capsys.readouterr()
    assert result.out == expected
    assert result.err == ""
    assert module.opened == []


def test_device_list_selector_can_select_one_of_multiple_adapters(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    assert main(["device", "list"]) == 0
    assert '"hid-b"' in capsys.readouterr().out

    assert main(["device", "info", "--device", "hid-b"]) == 0
    assert module.handle.path == b"hid-b"


def test_device_paths_are_json_escaped_and_selected_literally(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch, (b"bus\x1bport", b"path:6869642d61"))
    assert main(["device", "list"]) == 0
    output = capsys.readouterr().out
    assert '"bus\\u001bport"' in output
    assert "\x1b" not in output
    assert main(["device", "info", "--device", "path:6869642d61"]) == 0
    assert module.handle.path == b"path:6869642d61"
    assert main(["device", "info", "--device", "bus\x1bport"]) == 0
    assert module.handle.path == b"bus\x1bport"
    assert "\x1b" not in capsys.readouterr().out


def test_device_list_reports_enumeration_failure(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)

    def fail(*args):
        raise OSError("enumeration failed")

    monkeypatch.setattr(module, "enumerate", fail)
    assert main(["device", "list"]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert "failed to enumerate HID interfaces" in result.err
    assert module.opened == []


def test_device_list_reports_missing_hid_dependency(monkeypatch, capsys):
    from openhidbus.session import connection as session

    def missing_hid(name):
        raise ImportError("hid is not installed")

    monkeypatch.setattr(session, "import_module", missing_hid)
    assert main(["device", "list"]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert "install openhidbus[hid]" in result.err


def test_device_info_requires_selection_for_multiple_adapters(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    assert main(["device", "info"]) == 1
    assert "multiple OHBP adapters" in capsys.readouterr().err
    assert module.opened == []


def test_device_info_reports_invalid_channel_and_closes(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    report = bytearray(module.handle.features[0x20])
    report[38] = 1
    module.handle.features[0x20] = bytes(report)
    assert main(["device", "info"]) == 0
    assert "I2C 0: unavailable" in capsys.readouterr().out
    assert module.handle.output == []
    assert module.handle.closed


def test_device_info_reports_missing_adapter(monkeypatch, capsys):
    install_fake_hid(monkeypatch, ())
    assert main(["device", "info"]) == 1
    assert "no OHBP HID interfaces" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        ["i2cget", "--simulator", "1234", "-y", "0", "0x50"],
        [
            "spidev_test", "--simulator", "1234", "--channel", "0",
            "--cs", "0", "-s", "100000", "-p", "x",
        ],
    ],
)
def test_cli_rejects_simulator_option(args):
    with pytest.raises(SystemExit) as exc:
        _parser().parse_args(args)
    assert exc.value.code == 2
