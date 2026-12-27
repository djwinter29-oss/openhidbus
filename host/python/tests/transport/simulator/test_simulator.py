import json
import os
from pathlib import Path
from queue import Queue
import socket
import struct
import subprocess
import sys
from threading import Barrier, Event, Thread
from time import monotonic, sleep
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from openhidbus import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    SMBus,
    SessionMismatchError,
    SpiDev,
    TransportError,
    UnsupportedOperationError,
    open_simulator,
)
from openhidbus.i2c.clock import I2cClock
from openhidbus.protocol.hid import fragment_message
from openhidbus.protocol.stream import StreamHeader
from openhidbus.spi.clock import SpiClock
from openhidbus.transport.simulator import _session
from openhidbus.transport.simulator._session import Session
from openhidbus.transport.simulator._connection import Connection


@pytest.fixture(scope="module")
def simulator_port():
    server = Path(__file__).resolve().parents[4] / "simulator" / "server.py"
    if not server.is_file():
        pytest.skip("standalone simulator is not included in the Python distribution")
    process = subprocess.Popen(
        [sys.executable, str(server)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    lines = Queue()
    reader = Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
    reader.start()
    try:
        line = lines.get(timeout=10)
        assert line, "simulator failed to start"
        yield json.loads(line)["port"]
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()
        assert process.stderr is not None
        process.stderr.close()


def test_smbus_register_memory_and_private_sessions(simulator_port):
    with open_simulator(simulator_port) as adapter:
        assert adapter.identity.i2c_count == adapter.identity.spi_count == 1
        with SMBus(adapter.i2c_channel(0)) as bus:
            assert bus.read_byte_data(0x50, 0x10) == 0x10
            bus.write_byte_data(0x50, 0x10, 0xAB)
            assert bus.read_byte_data(0x50, 0x10) == 0xAB
            assert bus.read_i2c_block_data(0x50, 0xFE, 4) == [0xFE, 0xFF, 0, 1]
            with pytest.raises(UnsupportedOperationError):
                bus.read_block_data(0x50, 0x10)
            with open_simulator(simulator_port) as other:
                with SMBus(other.i2c_channel(0)) as other_bus:
                    assert other_bus.read_byte_data(0x50, 0x10) == 0x10
            assert bus.read_byte_data(0x50, 0x10) == 0xAB
        info = adapter.i2c_info(0)
        assert info.state == 0
        assert info.counters[0] == 1
        assert info.counters[2] == 5


def test_spidev_echo_and_limits(simulator_port):
    with open_simulator(simulator_port) as adapter:
        with SpiDev(adapter.spi_channel(0), 0) as spi:
            spi.max_speed_hz = 500_000
            spi.mode = 3
            spi.lsbfirst = True
            assert spi.xfer2([0x9F, 0, 0xFF]) == [0x9F, 0, 0xFF]
            assert spi.committed_speed_hz == 500_000
            with pytest.raises(ValueError):
                spi.xfer2(list(range(33)))
        info = adapter.spi_info(0)
        assert info.state == 0
        assert info.counters[0] == 1
        assert info.counters[2] == 1


def test_independent_channels_and_exclusive_handles(simulator_port):
    with open_simulator(simulator_port) as adapter:
        i2c_channel = adapter.i2c_channel(0)
        with pytest.raises(ValueError, match="already in use"):
            adapter.i2c_channel(0)
        with SMBus(i2c_channel) as bus, SpiDev(adapter.spi_channel(0), 0) as spi:
            spi.max_speed_hz = 500_000
            start = Barrier(2)

            def i2c_work():
                start.wait(timeout=5)
                return [bus.read_byte_data(0x50, i) for i in range(20)]

            def spi_work():
                start.wait(timeout=5)
                return [spi.xfer2([i]) for i in range(20)]

            with ThreadPoolExecutor(max_workers=2) as pool:
                i2c_result = pool.submit(i2c_work)
                spi_result = pool.submit(spi_work)
                assert i2c_result.result(timeout=10) == list(range(20))
                assert spi_result.result(timeout=10) == [[i] for i in range(20)]
        with SMBus(adapter.i2c_channel(0)) as bus:
            assert bus.read_byte_data(0x50, 3) == 3


def test_nack_preserves_peer_status_and_invalidates_channel(simulator_port):
    with open_simulator(simulator_port) as adapter:
        channel = adapter.i2c_channel(0)
        with pytest.raises(DeviceError) as error:
            channel.transfer(0x51, b"\x00", 1)
        assert (error.value.status, error.value.write_count, error.value.read_data) == (0x10, 0, b"")
        with pytest.raises(TransportError):
            channel.transfer(0x50, b"\x00", 1)
        channel.close()


def test_unexpected_clock_state_invalidates_all_channels(simulator_port, monkeypatch):
    with open_simulator(simulator_port) as adapter:
        i2c = adapter.i2c_channel(0)
        spi_channel = adapter.spi_channel(0)
        with SpiDev(spi_channel, 0) as spi:
            spi.max_speed_hz = 500_000
            assert spi.xfer2([1]) == [1]
            original = adapter.spi_info
            monkeypatch.setattr(adapter, "spi_info", lambda channel: replace(original(channel), state=3))
            with pytest.raises(SessionMismatchError):
                spi_channel.exchange(0, 0, False, False, 500_000, b"\x01", 1)
            with pytest.raises(TransportError):
                i2c.transfer(0x50, b"\x00", 1)
        i2c.close()


def test_post_clock_session_mismatch_reports_other_pending_channel(simulator_port, monkeypatch):
    with open_simulator(simulator_port) as adapter:
        session = adapter._session
        session.tracker.start(0x21, lambda seq: I2cClock(seq, 100_000))
        original = session.connection.feature
        spi_info_reads = 0

        def feature(report_id):
            nonlocal spi_info_reads
            report = original(report_id)
            if report_id == 0x40:
                spi_info_reads += 1
                if spi_info_reads == 2:
                    report = report[:4] + b"\x02\x00" + report[6:]
            return report

        monkeypatch.setattr(session.connection, "feature", feature)
        channel = adapter.spi_channel(0)
        with pytest.raises(SessionMismatchError) as error:
            channel.exchange(0, 0, False, False, 500_000, b"\x01", 1)
        assert error.value.affected_report_ids == (0x21,)
        channel.close()


@pytest.mark.parametrize(
    ("args", "stdout"),
    [
        (["i2cget", "-y", "0", "0x50", "0x10"], "0x10\n"),
        (["spidev_test", "--channel", "0", "--cs", "0", "-s", "500000",
          "-p", r"\x9f\x00"], "9f00\n"),
    ],
)
def test_cli_runs_against_simulator(simulator_port, args, stdout):
    environment = os.environ.copy()
    source = str(Path(__file__).resolve().parents[3] / "src")
    environment["PYTHONPATH"] = os.pathsep.join((source, environment.get("PYTHONPATH", "")))
    args = [args[0], "--simulator", str(simulator_port), *args[1:]]
    result = subprocess.run(
        [sys.executable, "-m", "openhidbus.cli", *args],
        capture_output=True, text=True, timeout=10, env=environment,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == stdout


def test_report_ipc_rejects_bad_input_and_detects_duplicate(simulator_port):
    with socket.create_connection(("127.0.0.1", simulator_port), timeout=2) as connection:
        with connection.makefile("rwb") as stream:
            def rpc(request):
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                return json.loads(stream.readline())

            assert "error" in rpc({"op": "feature", "id": 255})
            assert "error" in rpc({"op": "write", "report": "00"})
            identity = bytes.fromhex(rpc({"op": "feature", "id": 1})["report"])
            assert identity[:6] == b"\x01OHB1\x01"
            assert bytes.fromhex(rpc({"op": "feature", "id": 2})["report"]) == b"\x02" + bytes(63)
            message = struct.pack("<HBBHHHI", 1, 0x21, 0, 0, 0, 0, 100_000)
            frame = (bytes((0x21, 3, 0, len(message))) + message).ljust(64, b"\0")
            assert rpc({"op": "write", "report": frame.hex()}) == {"ok": True}
            response = bytes.fromhex(rpc({"op": "read"})["report"])
            assert response[7] == 0
            assert rpc({"op": "write", "report": frame.hex()}) == {"ok": True}
            duplicate = bytes.fromhex(rpc({"op": "read"})["report"])
            assert duplicate[7] == 8
            assert rpc({"op": "read"}) == {"report": None}


@pytest.mark.parametrize("status", [
    b"\x02\x01" + bytes(62),
    b"\x02\x02" + bytes(62),
    b"\x02\x00\x01" + bytes(61),
    b"\x03" + bytes(63),
    b"\x02" + bytes(62),
    None,
])
def test_discovery_rejects_nonready_or_invalid_reset_before_output(simulator_port, monkeypatch, status):
    original_feature = Connection.feature
    original_close = Connection.close
    calls = []

    def feature(connection, report_id):
        calls.append(report_id)
        if report_id == 2:
            if status is None:
                raise TransportError("reset status read failed")
            return status
        return original_feature(connection, report_id)

    closed = []

    def close(connection):
        closed.append(True)
        original_close(connection)

    monkeypatch.setattr(Connection, "feature", feature)
    monkeypatch.setattr(Connection, "close", close)
    monkeypatch.setattr(Connection, "write", lambda *_: pytest.fail("unexpected Output"))
    with pytest.raises((OpenHidBusError, TransportError)):
        open_simulator(simulator_port)
    assert calls == [1, 0x20, 0x40, 2]
    assert closed == [True]


def test_invalid_channel_response_does_not_fail_other_pending_channel():
    class ScriptedConnection:
        def __init__(self):
            self.written = []
            self.reports = []

        def write(self, report):
            self.written.append(report[0])

        def read(self, timeout=1.0):
            if len(self.written) < 2:
                return None
            if not self.reports:
                message = StreamHeader(1, 0x41, 0, 0, 0, 0).encode()
                message += (100_000).to_bytes(4, "little")
                self.reports = [
                    bytes((0x21, 0xFF)) + bytes(62),
                    fragment_message(0x41, message, 64)[0],
                ]
            return self.reports.pop(0)

    connection = ScriptedConnection()
    session = Session(connection, {0x21: (64, 0), 0x41: (64, 0)})
    with ThreadPoolExecutor(max_workers=2) as pool:
        i2c = pool.submit(session.execute, 0x21, lambda seq: I2cClock(seq, 100_000))
        spi = pool.submit(
            session.execute, 0x41,
            lambda seq: SpiClock(seq, 100_000, 100_000, 1_000_000, 100_000),
        )
        with pytest.raises(CompletionUnknownError) as error:
            i2c.result(timeout=3)
        assert error.value.affected_report_ids == (0x21,)
        assert spi.result(timeout=3) == (0, 100_000)
    with pytest.raises(TransportError):
        session.execute(0x21, lambda seq: I2cClock(seq, 100_000))
    assert sorted(connection.written) == [0x21, 0x41]


def test_unidentifiable_input_invalidates_both_outstanding_channels():
    class ScriptedConnection:
        def __init__(self):
            self.written = []

        def write(self, report):
            self.written.append(report[0])

        def read(self, timeout=1.0):
            if len(self.written) < 2:
                return None
            return bytes((0x7F,)) + bytes(63)

    connection = ScriptedConnection()
    session = Session(connection, {0x21: (64, 0), 0x41: (64, 0)})
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(session.execute, 0x21, lambda seq: I2cClock(seq, 100_000)),
            pool.submit(
                session.execute, 0x41,
                lambda seq: SpiClock(seq, 100_000, 100_000, 1_000_000, 100_000),
            ),
        ]
        for future in futures:
            with pytest.raises(CompletionUnknownError) as error:
                future.result(timeout=3)
            assert error.value.affected_report_ids == (0x21, 0x41)
    assert sorted(connection.written) == [0x21, 0x41]


def test_response_timeout_only_invalidates_waiting_channel(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(_session, "monotonic", lambda: now[0])

    class ScriptedConnection:
        def __init__(self):
            self.written = []

        def write(self, report):
            self.written.append(report[0])

        def read(self, timeout=1.0):
            if self.written[-1] == 0x21:
                now[0] = 3.0
                return None
            message = StreamHeader(1, 0x41, 0, 0, 0, 0).encode()
            message += (100_000).to_bytes(4, "little")
            return fragment_message(0x41, message, 64)[0]

    connection = ScriptedConnection()
    session = Session(connection, {0x21: (64, 0), 0x41: (64, 0)})
    with pytest.raises(CompletionUnknownError) as error:
        session.execute(0x21, lambda seq: I2cClock(seq, 100_000))
    assert error.value.affected_report_ids == (0x21,)
    assert session.execute(
        0x41, lambda seq: SpiClock(seq, 100_000, 100_000, 1_000_000, 100_000)
    ) == (0, 100_000)
    assert connection.written == [0x21, 0x41]


def test_report_ipc_validates_spi_polarity_before_clock(simulator_port):
    with socket.create_connection(("127.0.0.1", simulator_port), timeout=2) as connection:
        with connection.makefile("rwb") as stream:
            message = struct.pack("<HBBHHHBB", 1, 0x40, 0, 1, 1, 0x0800, 0, 0xA5)
            frame = (bytes((0x41, 3, 0, len(message))) + message).ljust(64, b"\0")
            for request in ({"op": "write", "report": frame.hex()}, {"op": "read"}):
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                response = json.loads(stream.readline())
            report = bytes.fromhex(response["report"])
            assert report[7] == 4  # UNSUPPORTED, before CLOCK_NOT_SET


def test_lost_response_invalidates_without_retry():
    class LostConnection:
        writes = 0

        def write(self, report):
            self.writes += 1

        def read(self, timeout=1.0):
            raise TransportError("lost")

    connection = LostConnection()
    session = Session(connection, {0x21: (64, 0)})
    with pytest.raises(CompletionUnknownError) as error:
        session.execute(0x21, lambda seq: I2cClock(seq, 100_000))
    assert error.value.affected_report_ids == (0x21,)
    assert connection.writes == 1
    with pytest.raises(TransportError):
        session.execute(0x21, lambda seq: I2cClock(seq, 100_000))
    assert connection.writes == 1


def test_socket_deadline_covers_slow_partial_response(monkeypatch):
    client, server = socket.socketpair()
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: client)
    connection = Connection(1234)

    def slowly_reply():
        try:
            server.recv(1024)
            for byte in b'{"ok":true}\n':
                sleep(0.04)
                server.sendall(bytes((byte,)))
        except OSError:
            pass
        finally:
            server.close()

    worker = Thread(target=slowly_reply)
    worker.start()
    start = monotonic()
    try:
        with pytest.raises(TransportError):
            connection.call({"op": "read"}, timeout=0.1)
        assert monotonic() - start < 1
    finally:
        connection.close()
        worker.join(timeout=2)
    assert not worker.is_alive()


def test_feature_transport_failure_invalidates_the_session():
    class BrokenConnection:
        def feature(self, report_id):
            raise TransportError("broken feature stream")

    session = Session(BrokenConnection(), {0x21: (64, 0), 0x41: (64, 0)})
    with pytest.raises(TransportError, match="broken feature stream"):
        session.feature(0x20)
    with pytest.raises(TransportError, match="unavailable"):
        session.execute(0x41, lambda seq: I2cClock(seq, 100_000))


def test_session_invalidation_reports_pending_request_to_waiter():
    class WaitingConnection:
        def __init__(self):
            self.written = Event()

        def write(self, report):
            self.written.set()

        def read(self, timeout=1.0):
            return None

    connection = WaitingConnection()
    session = Session(connection, {0x21: (64, 0), 0x41: (64, 0)})
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(session.execute, 0x21, lambda seq: I2cClock(seq, 100_000))
        assert connection.written.wait(timeout=2)
        assert session.invalidate_all() == (0x21,)
        with pytest.raises(CompletionUnknownError) as error:
            result.result(timeout=2)
    assert error.value.affected_report_ids == (0x21,)


def test_channel_invalidation_wakes_waiter_without_failing_other_channel():
    class WaitingConnection:
        def __init__(self):
            self.written = Event()

        def write(self, report):
            self.written.set()

        def read(self, timeout=1.0):
            return None

    connection = WaitingConnection()
    session = Session(connection, {0x21: (64, 0), 0x41: (64, 0)})
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(session.execute, 0x21, lambda seq: I2cClock(seq, 100_000))
        assert connection.written.wait(timeout=2)
        session.invalidate(0x21)
        with pytest.raises(CompletionUnknownError) as error:
            result.result(timeout=2)
    assert error.value.affected_report_ids == (0x21,)
    session.tracker.start(
        0x41, lambda seq: SpiClock(seq, 100_000, 100_000, 1_000_000, 100_000)
    )
