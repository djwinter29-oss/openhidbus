import json
import os
from pathlib import Path
from queue import Queue
import socket
import struct
import subprocess
import sys
from threading import Barrier, Thread
from concurrent.futures import ThreadPoolExecutor

import pytest

from openhidbus import (
    CompletionUnknownError,
    DeviceError,
    SMBus,
    SpiDev,
    TransportError,
    UnsupportedOperationError,
    open_simulator,
)
from openhidbus.i2c.clock import I2cClock
from openhidbus.transport.simulator._session import Session


@pytest.fixture(scope="module")
def simulator_port():
    server = Path(__file__).resolve().parents[4] / "simulator" / "server.py"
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
            message = struct.pack("<HBBHHHI", 1, 0x21, 0, 0, 0, 0, 100_000)
            frame = (bytes((0x21, 3, 0, len(message))) + message).ljust(64, b"\0")
            assert rpc({"op": "write", "report": frame.hex()}) == {"ok": True}
            response = bytes.fromhex(rpc({"op": "read"})["report"])
            assert response[7] == 0
            assert rpc({"op": "write", "report": frame.hex()}) == {"ok": True}
            duplicate = bytes.fromhex(rpc({"op": "read"})["report"])
            assert duplicate[7] == 8
            assert rpc({"op": "read"}) == {"report": None}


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
