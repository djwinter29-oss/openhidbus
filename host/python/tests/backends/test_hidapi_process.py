# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Process-isolated native HID backend behavior."""

import io
import os
import subprocess
import sys
from time import monotonic

import pytest

from openhidbus.backends.hidapi_frame import MAX_FRAME, read_frame, write_frame
from openhidbus.backends.hidapi_process import (
    HidProcessBusyError,
    HidProcessCleanupError,
    HidProcessError,
    ProcessHidDevice,
)
from openhidbus.backends.native import NativeCallWorker
from openhidbus.errors import UnsupportedOperationError


def test_blocked_native_call_cannot_hold_host_timeout_arbiter():
    device = ProcessHidDevice("tests.backends.process_device")
    worker = NativeCallWorker("test-process-hid")
    try:
        device.open_path(b"fake")
        started = monotonic()
        with pytest.raises(TimeoutError, match="exceeded"):
            worker.invoke(lambda: device.read(64, 100), 0.05)
        assert monotonic() - started < 0.15
    finally:
        assert worker.wait_idle(1)
        worker.close()
        device.close()


def test_busy_process_owner_reports_diagnostic_as_not_attempted():
    device = ProcessHidDevice("tests.backends.process_device")
    worker = NativeCallWorker("test-process-hid-diagnostic")
    try:
        device.open_path(b"fake")
        with pytest.raises(TimeoutError, match="exceeded"):
            worker.invoke(lambda: device.read(64, 100), 0.05)

        started = monotonic()
        with pytest.raises(HidProcessBusyError, match="diagnostic INFO was not attempted"):
            device.get_feature_report_if_idle(0x20, 64)
        assert monotonic() - started < 0.05
    finally:
        assert worker.wait_idle(1)
        worker.close()
        device.close()


def test_unexpected_child_error_retains_operation_and_remote_type():
    device = ProcessHidDevice("tests.backends.process_device")
    try:
        device.open_path(b"fake")
        with pytest.raises(HidProcessError) as caught:
            device.get_feature_report(0xFF, 64)
        assert caught.value.operation == "get_feature_report"
        assert caught.value.remote_type == "RuntimeError"
    finally:
        device.close()


def test_process_close_reports_pending_owner_for_retry(monkeypatch):
    device = ProcessHidDevice("tests.backends.process_device")
    device.open_path(b"fake")
    original = device._process.wait
    monkeypatch.setattr(
        device._process,
        "wait",
        lambda timeout: (_ for _ in ()).throw(subprocess.TimeoutExpired("hid-owner", timeout)),
    )

    with pytest.raises(HidProcessCleanupError, match="close\\(\\) may be retried") as caught:
        device.close()

    assert caught.value.process_id == device._process.pid
    assert caught.value.retryable
    assert device.close_pending
    assert not device.closed
    monkeypatch.setattr(device._process, "wait", original)
    device.close()
    assert device.closed
    assert not device.close_pending


def test_process_close_preserves_owner_error_across_pending_retry(monkeypatch):
    device = ProcessHidDevice("tests.backends.process_device")
    device.open_path(b"fake")
    original_wait = device._process.wait
    original_call = device._call_locked
    close_error = OSError("owner close failed")

    def fail_close(operation, argument):
        if operation == "close":
            original_call(operation, argument)
            raise close_error
        return original_call(operation, argument)

    monkeypatch.setattr(device, "_call_locked", fail_close)
    monkeypatch.setattr(
        device._process,
        "wait",
        lambda timeout: (_ for _ in ()).throw(subprocess.TimeoutExpired("hid-owner", timeout)),
    )

    with pytest.raises(HidProcessCleanupError) as caught:
        device.close()
    assert caught.value.close_error is close_error

    monkeypatch.setattr(device._process, "wait", original_wait)
    with pytest.raises(OSError, match="owner close failed"):
        device.close()
    assert device.closed
    with pytest.raises(OSError, match="owner close failed"):
        device.close()


def test_process_close_retries_an_unwritten_close_request(monkeypatch):
    device = ProcessHidDevice("tests.backends.process_device")
    device.open_path(b"fake")
    original_call = device._call_locked
    close_error = OSError("close request was not written")
    calls = 0

    def fail_before_write(operation, argument):
        nonlocal calls
        if operation == "close":
            calls += 1
            raise close_error
        return original_call(operation, argument)

    monkeypatch.setattr(device, "_call_locked", fail_before_write)
    with pytest.raises(HidProcessCleanupError) as caught, monkeypatch.context() as wait_patch:
        wait_patch.setattr(
            device._process,
            "wait",
            lambda timeout: (_ for _ in ()).throw(subprocess.TimeoutExpired("hid-owner", timeout)),
        )
        device.close()
    assert caught.value.close_error is close_error

    monkeypatch.setattr(device, "_call_locked", original_call)
    device.close()
    assert calls == 1
    assert device.closed
    assert device._close_requested


def test_owner_round_trip_and_error_mapping():
    device = ProcessHidDevice("tests.backends.process_device")
    try:
        device.open_path(b"fake")
        assert list(device.get_report_descriptor()) == [1]
        assert list(device.get_feature_report(0x20, 4)) == [0x20, 0, 0, 0]
        assert device.send_feature_report(b"\x02\x01") == 2
        assert device.write(b"\x21" + bytes(63)) == 64
        assert list(device.read(4, 0)) == [1, 0, 0, 0]
        with pytest.raises(OSError, match="read error"):
            device.get_feature_report(0xFE, 64)
        with pytest.raises(HidProcessError) as caught:
            device.get_feature_report(0xFD, 64)
        assert isinstance(caught.value.remote_args[0], str)
    finally:
        device.close()
    with pytest.raises(OSError, match="closed"):
        device.write(b"")


def test_owner_enumerates_and_returns_only_selection_fields():
    device = ProcessHidDevice("tests.backends.process_device")
    try:
        assert device.enumerate() == [
            {
                "path": b"ohbp",
                "usage_page": 0xFF4F,
                "usage": 0x4842,
                "bus_type": 1,
                "interface_number": 2,
            },
            {"path": b"other", "usage_page": 1, "usage": 6},
        ]
    finally:
        device.close()


def test_native_discovery_never_calls_the_binding_in_the_host(monkeypatch):
    from importlib import import_module

    from openhidbus.backends import hidapi_discovery as discovery

    module = import_module("tests.backends.process_device")

    def host_enumerate(*args):
        raise AssertionError("native enumeration ran in the host process")

    monkeypatch.setattr(module, "enumerate", host_enumerate)
    binding = discovery._OwnerBinding("tests.backends.process_device")
    monkeypatch.setattr(discovery, "_load_hid", lambda: binding)

    assert discovery.discover_selectors() == ("ohbp",)


def _run_device_list(tmp_path, binding):
    for name in ("hid", "hidraw"):
        (tmp_path / f"{name}.py").write_text(binding)
    script = (
        "import sys\n"
        "from openhidbus.cli import main\n"
        "status = main(['device', 'list'])\n"
        "assert 'hid' not in sys.modules and 'hidraw' not in sys.modules, 'binding imported'\n"
        "sys.exit(status)\n"
    )
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        (str(tmp_path), os.getcwd(), os.path.join(os.getcwd(), "src"))
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=environment,
        timeout=30,
        check=False,
    )


def test_cli_device_list_never_imports_the_binding_in_the_host(tmp_path):
    result = _run_device_list(
        tmp_path, "from tests.backends.process_device import device, enumerate\n"
    )
    assert result.returncode == 0, result.stderr
    assert '"ohbp"' in result.stdout


def test_cli_device_list_reports_why_the_binding_cannot_load(tmp_path):
    result = _run_device_list(tmp_path, "raise ImportError('libhidapi is missing')\n")
    assert result.returncode == 1
    assert "requires a working hidapi binding" in result.stderr
    assert "libhidapi is missing" in result.stderr


def test_owner_reports_unloadable_bindings_with_install_hint():
    device = ProcessHidDevice("tests.backends.missing_hid_module")
    with pytest.raises(
        UnsupportedOperationError, match="check openhidbus installation.*missing_hid_module"
    ):
        device.open_path(b"fake")
    # The owner has already exited, so closing reports no cleanup failure.
    device.close()


def test_owner_rejects_a_module_that_is_not_the_hidapi_binding(tmp_path, monkeypatch):
    # The unrelated "hid" package on PyPI provides hid.Device instead of hid.device.
    (tmp_path / "other_hid.py").write_text("class Device:\n    pass\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    device = ProcessHidDevice("other_hid")
    with pytest.raises(UnsupportedOperationError, match="other_hid module is not the hidapi"):
        device.enumerate()
    device.close()


def test_owner_start_failure_reports_child_diagnostic(tmp_path, monkeypatch):
    (tmp_path / "failing_hid.py").write_text(
        "def enumerate(*args):\n    return []\n\n"
        "def device():\n    raise RuntimeError('no HID backend')\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    device = ProcessHidDevice("failing_hid")
    with pytest.raises(OSError, match="unavailable: RuntimeError: no HID backend"):
        device.open_path(b"fake")
    device.close()


@pytest.mark.parametrize("payload", [b"\x80\x05garbage", b"short", b'{"x":1}'])
def test_malformed_owner_response_is_a_transport_failure(payload):
    device = ProcessHidDevice("tests.backends.process_device")
    stdout = device._stdout
    try:
        length = len(payload) + (0 if payload != b"short" else 10)
        device._stdout = io.BytesIO(length.to_bytes(4, "little") + payload)
        with pytest.raises(OSError, match="HID process"):
            device.get_feature_report(0x20, 64)
    finally:
        device._stdout = stdout
        device._close_started = True
        device._stdin.close()
        device._process.wait(timeout=1)
        stdout.close()
        device._stderr.close()


def _call_with_owner_response(response, call):
    device = ProcessHidDevice("tests.backends.process_device")
    stdout = device._stdout
    try:
        frame = io.BytesIO()
        write_frame(frame, response)
        device._stdout = io.BytesIO(frame.getvalue())
        return call(device)
    finally:
        device._stdout = stdout
        device._close_started = True
        device._stdin.close()
        device._process.wait(timeout=1)
        stdout.close()
        device._stderr.close()


@pytest.mark.parametrize(
    ("response", "error", "message"),
    [
        ((), OSError, "invalid HID process response"),
        (("bogus", 1), OSError, "invalid HID process response"),
        (("ok",), OSError, "invalid HID process result"),
        (("error", 1, ()), OSError, "invalid HID process error"),
        (("error", "OSError"), OSError, "invalid HID process status"),
        (("error", "OSError", ("denied",)), OSError, "denied"),
        (("error", "TypeError", ("bad",)), ValueError, "bad"),
        (("error", "AttributeError", ("missing",)), AttributeError, "missing"),
        (("error", "KeyError", ("k",)), HidProcessError, "KeyError"),
        (("ok", "not a list"), OSError, "invalid HID Feature report response"),
    ],
)
def test_owner_response_is_validated(response, error, message):
    with pytest.raises(error, match=message):
        _call_with_owner_response(response, lambda device: device.get_feature_report(0x20, 64))


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda device: device.get_report_descriptor(), "report-descriptor"),
        (lambda device: device.send_feature_report(b"\x01"), "Feature write"),
        (lambda device: device.write(b"\x21"), "Output"),
        (lambda device: device.read(64, 1), "Input"),
        (lambda device: device.enumerate(), "enumeration"),
    ],
)
def test_owner_result_type_is_validated_per_operation(call, message):
    with pytest.raises(OSError, match=message):
        _call_with_owner_response(("ok", object.__name__), call)


def test_owner_import_path_is_limited_to_package_and_hid_roots(tmp_path):
    from pathlib import Path

    import openhidbus
    from openhidbus.backends.hidapi_process import _owner_import_path

    package_root = str(Path(openhidbus.__file__).parents[1])
    tests_root = str(Path(__file__).parents[2])

    assert _owner_import_path("tests.backends.process_device", None) == os.pathsep.join(
        (package_root, tests_root)
    )
    assert _owner_import_path("tests.backends.missing_hid_module", str(tmp_path)) == (
        os.pathsep.join((package_root, str(tmp_path)))
    )


def _run_owner(monkeypatch, requests, raw=b""):
    from openhidbus.backends import hidapi_process_owner as owner

    stream = io.BytesIO()
    for request in requests:
        owner._write(stream, request)
    stream.write(raw)
    stream.seek(0)
    responses = io.BytesIO()
    status = owner.serve("tests.backends.process_device", stream, responses)
    responses.seek(0)
    decoded = []
    while (value := read_frame(responses)) is not None:
        decoded.append(value)
    return status, decoded


def test_owner_main_serves_framed_requests(monkeypatch):
    status, decoded = _run_owner(
        monkeypatch,
        (
            ("open_path", b"fake"),
            ("get_report_descriptor", None),
            ("get_feature_report", (0x20, 2)),
            ("get_feature_report", (0xFE, 2)),
            ("get_feature_report", (0xFD, 2)),
            ("send_feature_report", b"\x01\x02"),
            ("write", b"\x21\x00\x00"),
            ("read", (2, 0)),
            ("unknown", None),
            ("close", None),
        ),
    )

    assert status == 0
    assert decoded[:5] == [
        ("ok", None),
        ("ok", [1]),
        ("ok", [0x20, 0]),
        ("error", "OSError", ("read error",)),
        ("error", "RuntimeError", (decoded[4][2][0],)),
    ]
    assert isinstance(decoded[4][2][0], str)
    assert decoded[5:] == [
        ("ok", 2),
        ("ok", 3),
        ("ok", [1, 0]),
        ("error", "ValueError", ("unsupported HID process operation: unknown",)),
        ("ok", None),
    ]


def test_owner_serve_enumerates_only_selection_fields(monkeypatch):
    status, decoded = _run_owner(monkeypatch, (("enumerate", (0, 0)),))

    assert status == 0
    assert decoded == [
        (
            "ok",
            [
                {
                    "path": b"ohbp",
                    "usage_page": 0xFF4F,
                    "usage": 0x4842,
                    "bus_type": 1,
                    "interface_number": 2,
                },
                {"path": b"other", "usage_page": 1, "usage": 6},
            ],
        )
    ]


def test_owner_main_exits_cleanly_at_end_of_input(monkeypatch):
    assert _run_owner(monkeypatch, (("open_path", b"fake"),)) == (0, [("ok", None)])


def test_owner_main_reports_close_failure(monkeypatch):
    from tests.backends import process_device

    def failing_close(self):
        raise OSError("close failed")

    monkeypatch.setattr(process_device.Device, "close", failing_close)

    assert _run_owner(monkeypatch, (("close", None),)) == (
        1,
        [("error", "OSError", ("close failed",))],
    )


def _raw_frame(value):
    frame = io.BytesIO()
    write_frame(frame, value)
    return frame.getvalue()


@pytest.mark.parametrize(
    ("raw", "error", "message"),
    [
        (b"\x01\x00", OSError, "truncated frame length"),
        (b"\x08\x00\x00\x00\x00", OSError, "truncated frame"),
        ((MAX_FRAME + 1).to_bytes(4, "little"), OSError, "exceeds"),
        (_raw_frame(("a", 1, 2)), ValueError, "invalid HID owner request"),
        (_raw_frame((1, 2)), ValueError, "invalid HID owner operation"),
    ],
)
def test_owner_main_rejects_malformed_requests(monkeypatch, raw, error, message):
    with pytest.raises(error, match=message):
        _run_owner(monkeypatch, (), raw)


def test_frames_round_trip_tagged_values_and_reject_oversize():
    value = ("ok", [{"path": b"\x00p", "usage": 1}], (None, 1.5, True, "s"))
    assert read_frame(io.BytesIO(_raw_frame(value))) == value
    with pytest.raises(OSError, match="exceeds"):
        write_frame(io.BytesIO(), b"x" * MAX_FRAME)
    with pytest.raises(TypeError):
        write_frame(io.BytesIO(), object())
    for bad in (b'{"b":"zz"}', b'{"q":1}', b'{"b":1,"t":2}', b"\xff"):
        with pytest.raises(OSError, match="invalid frame"):
            read_frame(io.BytesIO(len(bad).to_bytes(4, "little") + bad))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_owner_runs_outside_the_terminal_process_group():
    device = ProcessHidDevice("tests.backends.process_device")
    try:
        assert os.getpgid(device._process.pid) != os.getpgid(0)
    finally:
        device.close()


def test_owner_stdout_text_does_not_corrupt_frames(tmp_path, monkeypatch):
    module = tmp_path / "noisy_hid.py"
    module.write_text(
        "print('noise from the HID binding')\n"
        "from tests.backends.process_device import Device, device, enumerate\n"
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(tmp_path), os.getcwd())))
    device = ProcessHidDevice("noisy_hid")
    try:
        assert device.get_report_descriptor() == [1]
    finally:
        device.close()
