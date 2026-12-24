"""Hardware-free checks for the OHBP development profile, not a host driver."""

import json
import struct
import unittest
from pathlib import Path


CORPUS = json.loads(
    Path(__file__).with_name("ohbp-development.json").read_text(encoding="utf-8")
)
I2C_CASES = {c["name"]: c for c in CORPUS["i2c_cases"]}
FEATURES = {
    c["name"]: bytes.fromhex(c["report"])
    for c in CORPUS["feature_cases"]
    if c["fixture"].startswith("i2c")
}
FEATURE_WRITES = {
    c["name"]: c for c in CORPUS["feature_writes"] if c["fixture"].startswith("i2c")
}

FIXTURES = {"i2c": ("i2c-info", 0x20), "i2c1": ("i2c1-info", 0x22)}
STD_CLOCKS = (10, 100, 400, 1000)
REPORT = 64
DISCARD = "discard"
BUS_STATUSES = {0x00, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15}


def validate_info(report: bytes, report_id: int, *,
                  newer_minor: bool = False) -> dict:
    """Host-side validation of I²C INFO (Feature 0x20 + 2i).

    ``newer_minor`` models a released device advertising a newer compatible
    minor: unassigned extensible bits are ignored, never used.
    """
    if len(report) != REPORT or report[0] != report_id:
        raise ValueError("Feature length or ID")
    d = report[1:]
    features, state = d[0], d[1]
    max_write, max_read, operation_ms, clock = struct.unpack_from("<4H", d, 2)
    reset, epoch, std, topology = d[10:14]
    (stretch,) = struct.unpack_from("<H", d, 14)
    line = d[16]
    if newer_minor:
        features, std, line = features & 0x1F, std & 0x0F, line & 0x83
    if (features & 0xE0 or state > 2 or reset or std & 0xF0 or topology > 1
            or line & 0x7C or (not line & 0x80 and line & 3)
            or (not newer_minor and any(d[17:]))):
        raise ValueError("reserved")
    if not (0 < max_write <= REPORT - 10 and 0 < max_read <= REPORT - 10):
        raise ValueError("limits")
    if not operation_ms or stretch > operation_ms:
        raise ValueError("timing")
    if not 1 <= clock <= 1000:
        raise ValueError("clock")
    ten_bit = features & 1
    longest = max(max_write + (2 if ten_bit else 1),
                  max_read + (3 if ten_bit else 1))
    if features & 2:
        longest = max(longest, max_write + max_read + (3 if ten_bit else 2))
    listed = [rate for bit, rate in enumerate(STD_CLOCKS) if std >> bit & 1]
    for rate in [clock] + listed:
        if operation_ms * rate < 9 * longest:
            raise ValueError("execution budget")
    return {
        "features": features, "state": state, "max_write": max_write,
        "max_read": max_read, "operation_ms": operation_ms, "clock": clock,
        "epoch": epoch, "std_clocks": listed, "topology": topology,
        "stretch_ms": stretch, "line_state": line,
    }


def classify_feature_write(report: bytes, report_id: int,
                           info: dict | None = None) -> str:
    """Device-side check of an I²C Feature SET_REPORT: clock, reset or bus clear."""
    if len(report) != REPORT or report[0] != report_id:
        raise ValueError("Feature write length or ID")
    data = report[1:]
    clock = int.from_bytes(data[8:10], "little")
    reset = data[10]
    if any(data[:8]) or any(data[11:]) or reset > 2 or bool(clock) == bool(reset):
        raise ValueError("malformed Feature write")
    if reset == 2:
        if not info or not info["features"] & 0x10 or info["topology"] != 1:
            raise ValueError("bus clear not permitted")
        return "bus-clear"
    return "reset" if reset else "clock"


def check_request(report: bytes, info: dict, last_id: int | None):
    """Device validation order for an Idle channel: status, DISCARD or None."""
    if len(report) != REPORT:
        return DISCARD
    seq, epoch, cmd, address, write_count, read_count = struct.unpack_from(
        "<BBBHHH", report, 1)
    data = report[10:]
    if seq == 0 or info["state"] == 2:
        return DISCARD
    if epoch != info["epoch"]:
        return 0x02
    if seq | epoch << 8 == last_id:
        return 0x08
    if cmd != 0x20:
        return 0x03  # Including SPI_EXCHANGE 0x40 and retired codes.
    if address & 0x7C00 or write_count > len(data) or any(data[write_count:]):
        return 0x01
    ten_bit = bool(address & 0x8000)
    if not ten_bit and not 0x08 <= address <= 0x77:
        return 0x05
    w = write_count
    features = info["features"]
    if (ten_bit and not features & 1) or (w and read_count and not features & 2):
        return 0x04
    if not w and not read_count and not features & 4:
        return 0x04
    if w > info["max_write"] or read_count > info["max_read"]:
        return 0x06
    if info["state"] == 1:
        return 0x0A
    if info["topology"] == 0 and not features & 8:
        return 0x07
    line = info["line_state"]
    if line & 0x80 and line & 3 != 3:
        return 0x07  # Acquisition sees a low line: no START.
    return None


def check_response(request: bytes, response: bytes) -> int:
    """Host-side structural checks of a response to a validated request."""
    if (len(response) != REPORT or response[:3] != request[:3]
            or response[4:6] != request[4:6]):
        raise ValueError("report ID, transaction ID or address")
    status, sent, received = struct.unpack_from("<BxxHH", response, 3)
    req_sent, req_received = struct.unpack_from("<HH", request, 6)
    data = response[10:]
    if status == 0x00:
        if (sent, received) != (req_sent, req_received):
            raise ValueError("OK counts")
        if any(data[received:]):
            raise ValueError("padding")
        return status
    if any(data):
        raise ValueError("error with data")
    if status in (0x10, 0x11, 0x12, 0x13, 0x14):
        if sent != 0xFFFF and sent > req_sent:
            raise ValueError("sent count")
        if received == 0xFFFF and not req_received or (
                received != 0xFFFF and received > req_received):
            raise ValueError("received count")
    elif sent or received:
        raise ValueError("counts on a non-bus error")
    return status


def build(report_id: int, seq: int, write: bytes, read_count: int,
          cmd: int = 0x20, address: int = 0x50, epoch: int = 0) -> bytes:
    report = struct.pack("<BBBBHHH", report_id, seq, epoch, cmd, address,
                         len(write), read_count)
    return (report + write).ljust(REPORT, b"\0")


class FakeChannel:
    """Device model of one I²C channel with asynchronous channel reset."""

    def __init__(self, info_name: str = "i2c-info", report_id: int = 0x20):
        self.report = bytearray(FEATURES[info_name])
        self.report_id = report_id
        self.last_id = None
        self.out_buffer = []  # Received by the endpoint, not yet dispatched.
        self.in_queue = []  # Queued or armed on the IN endpoint.
        self.pinned = 0  # Leading Input reports that cannot be withdrawn.
        self.executing = None
        self.resetting = False
        self.cleanup_ok = True
        self.bus = []
        self.stops = 0
        self.clear_requested = False
        self.stuck_bits = 0  # SCL pulses a target needs before releasing SDA.

    def info(self) -> bytes:
        return bytes(self.report)

    @property
    def parsed(self) -> dict:
        return validate_info(self.info(), self.report_id)

    def idle(self) -> bool:
        return not (self.resetting or self.executing or self.in_queue)

    def receive_output(self, report: bytes) -> None:
        self.out_buffer.append(report)

    def dispatch(self, *, hold: bool = False) -> None:
        report = self.out_buffer.pop(0)
        if not self.idle():
            return  # Busy or resetting: discard without reply or ID record.
        status = check_request(report, self.parsed, self.last_id)
        if status == DISCARD:
            return
        self.last_id = int.from_bytes(report[1:3], "little")
        if status is None:
            write_count, read_count = struct.unpack_from("<HH", report, 6)
            self.bus.append(report[10:10 + write_count])
            response = report[:3] + b"\x00" + report[4:10] + b"\xab" * read_count
        else:
            response = report[:3] + bytes([status]) + report[4:6] + bytes(4)
        self.executing = response.ljust(REPORT, b"\0")
        if not hold:
            self.complete()

    def complete(self) -> None:
        self.in_queue.append(self.executing)
        self.executing = None

    def deliver(self) -> bytes | None:
        if not self.in_queue:
            return None
        self.pinned = max(0, self.pinned - 1)
        return self.in_queue.pop(0)

    def write_clock(self, khz: int) -> None:
        report = bytearray(REPORT)
        report[0] = self.report_id
        report[9:11] = khz.to_bytes(2, "little")
        classify_feature_write(bytes(report), self.report_id)
        info = self.parsed
        if not self.idle() or info["state"] != 0:
            raise ValueError("stall: channel not Idle and operational")
        if khz not in info["std_clocks"]:
            raise ValueError("stall: rate not supported by this fixture")
        self.report[9:11] = khz.to_bytes(2, "little")

    def write_reset(self, value: int = 1) -> None:
        """SET_REPORT completes at once; the reset proceeds asynchronously."""
        report = bytearray(REPORT)
        report[0], report[11] = self.report_id, value
        kind = classify_feature_write(bytes(report), self.report_id, self.parsed)
        self.clear_requested |= kind == "bus-clear"
        self.resetting = True
        self.report[2] = 2
        self.out_buffer.clear()

    def run_reset(self) -> bool:
        """Advance the reset; return True once it has completed."""
        if not self.resetting:
            return False
        if self.executing:
            self.stops += 1
            self.executing = None
        self.in_queue = self.in_queue[:self.pinned]
        if self.in_queue:
            return False  # Never publish the epoch with old Input pending.
        self.last_id = None
        if self.clear_requested and self.report[17] == 0x82:
            if self.stuck_bits <= 9:  # At most nine pulses, then STOP.
                self.report[17] = 0x83
                self.stuck_bits = 0
        self.clear_requested = False
        self.report[2] = 0 if self.cleanup_ok else 1
        self.report[12] = (self.report[12] + 1) % 256
        self.resetting = False
        return True


class HostChannel:
    """Host model: channel reset with epoch polling, then one request at a time."""

    def __init__(self, device: FakeChannel):
        self.device = device
        self.state = "needs-reset"
        self.reset_from = None
        self.outstanding = None
        self.epoch = None  # Confirmed by the INFO read that ends a reset.
        self.seq = 0
        self.inhibited_resets = 0
        self.os_queue = []  # Input already sent by the device, not yet read.
        self.stale = 0  # Discarded Input reports, counted per channel.
        self.faults = []  # Reported ownership or device faults.

    def reset(self, *, fenced: bool = True, explicit: bool = False) -> None:
        self.outstanding = None
        if not fenced:
            self.state = "needs-reset"
            raise RuntimeError("host Output cannot be cancelled and joined")
        if self.state == "inhibited" and not explicit:
            raise RuntimeError("inhibited: further resets need user action")
        self.reset_from = validate_info(self.device.info(),
                                        self.device.report_id)["epoch"]
        self.device.write_reset()
        self.state = "resetting"

    def poll(self, report: bytes | None = None) -> str:
        info = validate_info(report or self.device.info(), self.device.report_id)
        if (self.state == "resetting" and info["epoch"] != self.reset_from
                and info["state"] != 2):
            if info["state"] == 0:
                self.state, self.inhibited_resets = "ready", 0
                self.epoch, self.seq = info["epoch"], 0
            else:
                self.inhibited_resets += 1
                self.state = ("inhibited" if self.inhibited_resets >= 2
                              else "needs-reset")
            self.os_queue.clear()  # Drain queued Input without waiting.
        return self.state

    def send(self, write: bytes, read_count: int = 0) -> int:
        if self.state != "ready" or self.outstanding is not None:
            raise RuntimeError("channel isolated")
        self.seq = self.seq % 255 + 1
        self.outstanding = self.seq | self.epoch << 8
        report_id = self.device.report_id + 1
        self.device.receive_output(build(report_id, self.seq, write, read_count,
                                         epoch=self.epoch))
        return self.outstanding

    def receive(self, response: bytes) -> int | None:
        txid = int.from_bytes(response[1:3], "little")
        if self.state != "ready" or txid != self.outstanding:
            self.stale += 1
            if self.state == "ready" and response[2] == self.epoch:
                self.faults.append("ownership or device")  # Cannot be ours.
            return None
        self.outstanding = None
        if response[3] == 0x02:  # STALE_EPOCH: another client reset it.
            self.faults.append("ownership")
            self.state = "needs-reset"  # Never resubmit; reset first.
        return response[3]

    def completion_unknown(self) -> None:
        self.outstanding = None
        self.state = "needs-reset"


def acquisition_trace(info_report: bytes, events: list[tuple[int, str]],
                      bus_free: int = 5) -> list[str]:
    """Acquisition decisions in microseconds with a 5 us fixture bus-free time."""
    info = validate_info(info_report, 0x20)
    guard = max(50, -(-1000 // info["clock"]))
    monitored = info["topology"] == 0
    refuse = monitored and not info["features"] & 8
    high_since = None
    qualified = False
    trace = []
    for now, event in events:
        if event == "sleep":
            high_since, qualified = None, False
        elif event in ("peer START", "low"):
            high_since = None
        elif event in ("STOP", "own STOP", "quiescent reset"):
            high_since = now
        elif event == "high":
            if not monitored and high_since is None:
                high_since = now
        elif event == "acquire":
            needed = bus_free if qualified else bus_free + guard
            if not refuse and high_since is not None and now - high_since >= needed:
                trace.append("START")
                qualified = True
                high_since = None
            else:
                trace.append("BUS_BUSY")
        else:
            raise ValueError(event)
    return trace


class I2CVectors(unittest.TestCase):
    def test_feature_vectors(self):
        for case in CORPUS["feature_cases"]:
            if not case["fixture"].startswith("i2c"):
                continue
            with self.subTest(name=case["name"]):
                report = FEATURES[case["name"]]
                report_id = FIXTURES[case["fixture"]][1]
                newer = case.get("newer_minor", False)
                if case["expected"] == "accept":
                    validate_info(report, report_id, newer_minor=newer)
                else:
                    with self.assertRaises(ValueError):
                        validate_info(report, report_id, newer_minor=newer)

    def test_feature_writes(self):
        for name, case in FEATURE_WRITES.items():
            with self.subTest(name=name):
                default, report_id = FIXTURES[case["fixture"]]
                info = validate_info(FEATURES[case.get("info", default)], report_id)
                report = bytes.fromhex(case["report"])
                if case["expected"] == "accept":
                    expected = {0: "clock", 1: "reset", 2: "bus-clear"}[report[11]]
                    self.assertEqual(
                        classify_feature_write(report, report_id, info), expected)
                else:
                    with self.assertRaises(ValueError):
                        classify_feature_write(report, report_id, info)

    def test_exchange_vectors(self):
        for name, case in I2C_CASES.items():
            with self.subTest(name=name):
                default, report_id = FIXTURES[case["fixture"]]
                info = validate_info(FEATURES[case.get("info", default)], report_id)
                request = bytes.fromhex(case["output"])
                self.assertEqual(request[0], report_id + 1)
                expected = check_request(request, info, case.get("last_id"))
                if case["input"] is None:
                    self.assertEqual((expected, case["bus"]), (DISCARD, []))
                    continue
                status = check_response(request, bytes.fromhex(case["input"]))
                if status in BUS_STATUSES:
                    self.assertIsNone(expected)
                    self.assertTrue(case["bus"])
                else:
                    self.assertEqual((expected, case["bus"]), (status, []))

    def test_progress_counts(self):
        def counts(name):
            return struct.unpack_from("<BxxHH", bytes.fromhex(I2C_CASES[name]["input"]), 3)
        # Address phases are never counted; only payload bytes are.
        self.assertEqual(counts("i2c1-probe-nack"), (0x10, 0, 0))
        self.assertEqual(counts("i2c-read-address-nack"), (0x10, 1, 0))
        self.assertEqual(counts("i2c-nack-before-repeated-start"), (0x11, 1, 0))
        self.assertEqual(counts("i2c-stretch-timeout"), (0x13, 0, 1))
        self.assertEqual(counts("i2c-unclassified-nack"), (0x14, 0xFFFF, 0))

    def test_budget_covers_standard_clocks(self):
        tight = FEATURES["i2c-info-tight-budget"]
        self.assertEqual(validate_info(tight, 0x20)["std_clocks"], [100])
        report = bytearray(tight)
        report[13] = 0x03  # Adding 10 kHz needs 594 clocks in 50 ms.
        with self.assertRaisesRegex(ValueError, "execution budget"):
            validate_info(bytes(report), 0x20)
        report[13] = 0x02
        report[1] = 0x03  # Ten-bit write-read needs 9 * 67 clocks.
        report[7:9] = (6).to_bytes(2, "little")
        with self.assertRaisesRegex(ValueError, "execution budget"):
            validate_info(bytes(report), 0x20)
        report[7:9] = (7).to_bytes(2, "little")
        validate_info(bytes(report), 0x20)


class I2CSequencing(unittest.TestCase):
    def ready(self, info_name="i2c-info", report_id=0x20):
        device = FakeChannel(info_name, report_id)
        host = HostChannel(device)
        host.reset()
        self.assertTrue(device.run_reset())
        self.assertEqual(host.poll(), "ready")
        return device, host

    def test_reset_is_asynchronous_and_publishes_epoch(self):
        device = FakeChannel()
        host = HostChannel(device)
        with self.assertRaises(RuntimeError):
            host.send(b"\x10")  # Exclusive open does not prove idle.
        host.reset()
        self.assertEqual(validate_info(device.info(), 0x20)["state"], 2)
        self.assertEqual(host.poll(), "resetting")
        self.assertTrue(device.run_reset())
        info = validate_info(device.info(), 0x20)
        self.assertEqual((info["state"], info["epoch"]), (0, 1))
        self.assertEqual(host.poll(), "ready")
        self.assertEqual(host.send(b"\x10", 2), 0x0101)  # seq 1, epoch 1.

    def test_seq_wraps_and_restarts_after_each_reset(self):
        device, host = self.ready()
        for seq in list(range(1, 256)) + [1, 2]:
            self.assertEqual(host.send(b"\x10"), seq | 1 << 8)
            device.dispatch()
            self.assertEqual(host.receive(device.deliver()), 0x00)
        host.reset()
        device.run_reset()
        host.poll()
        self.assertEqual(host.send(b"\x10"), 0x0201)  # seq 1, new epoch 2.

    def test_stale_epoch_after_foreign_reset(self):
        device, host = self.ready()
        device.write_reset()  # Another client resets the channel.
        device.run_reset()
        txid = host.send(b"\x10\xab")
        device.dispatch()
        response = device.deliver()
        self.assertEqual((txid, device.bus), (0x0101, []))
        self.assertEqual(response, bytes.fromhex("21 01 01 02 5000").ljust(REPORT, b"\0"))
        self.assertEqual(host.receive(response), 0x02)
        self.assertEqual((host.state, host.faults), ("needs-reset", ["ownership"]))
        with self.assertRaises(RuntimeError):
            host.send(b"\x10\xab")  # Not resubmitted before a reset.
        host.reset()
        device.run_reset()
        self.assertEqual(host.poll(), "ready")
        self.assertEqual(host.send(b"\x10\xab"), 0x0301)
        device.dispatch()
        self.assertEqual(host.receive(device.deliver()), 0x00)

    def test_stale_report_with_current_epoch_is_a_fault(self):
        device, host = self.ready()
        txid = host.send(b"\x10")
        device.dispatch()
        foreign = bytearray(device.in_queue[0])
        foreign[1] = 9  # Same epoch, another seq: not this owner's request.
        self.assertIsNone(host.receive(bytes(foreign)))
        self.assertEqual((host.stale, host.faults), (1, ["ownership or device"]))
        self.assertEqual(host.outstanding, txid)  # Keeps waiting.
        self.assertEqual(host.receive(device.deliver()), 0x00)

    def test_epoch_wraps_and_late_snapshot_is_ignored(self):
        device = FakeChannel("i2c-info-epoch-255")
        host = HostChannel(device)
        stale = device.info()
        host.reset()
        self.assertTrue(device.run_reset())
        self.assertEqual(host.poll(stale), "resetting")  # Same epoch, state 0.
        self.assertEqual(validate_info(device.info(), 0x20)["epoch"], 0)
        self.assertEqual(host.poll(), "ready")

    def test_repeated_reset_increments_epoch_once(self):
        device = FakeChannel()
        host = HostChannel(device)
        host.reset()
        device.write_reset()  # Control request timed out; host wrote again.
        self.assertTrue(device.run_reset())
        self.assertFalse(device.run_reset())
        self.assertEqual(validate_info(device.info(), 0x20)["epoch"], 1)
        self.assertEqual(host.poll(), "ready")

    def test_reset_discards_buffered_output(self):
        device, host = self.ready()
        host.send(b"\x10\xab")
        host.completion_unknown()  # Request may still sit in the endpoint.
        host.reset()
        self.assertEqual(device.out_buffer, [])
        device.run_reset()
        host.poll()
        self.assertEqual(device.bus, [])

    def test_output_arriving_during_reset_is_discarded(self):
        device, host = self.ready()
        device.write_reset()
        device.receive_output(build(0x21, 9, b"\x10\xab", 0))
        device.dispatch()
        self.assertTrue(device.run_reset())
        self.assertEqual((device.bus, device.in_queue), ([], []))

    def test_stale_input_withheld_until_epoch(self):
        device, host = self.ready()
        txid = host.send(b"\x10\xab")
        device.dispatch()
        device.pinned = 1  # Response already armed; cannot be withdrawn.
        host.completion_unknown()
        host.reset()
        self.assertFalse(device.run_reset())
        self.assertEqual(host.poll(), "resetting")
        old = device.deliver()
        self.assertEqual(int.from_bytes(old[1:3], "little"), txid)
        self.assertIsNone(host.receive(old))  # Discarded during the reset.
        self.assertTrue(device.run_reset())
        self.assertEqual(host.poll(), "ready")
        self.assertEqual(host.send(b"\x10\xab"), 0x0201)
        self.assertEqual((txid, old[2], host.stale), (0x0101, 1, 1))
        device.dispatch()
        self.assertEqual(host.receive(device.deliver()), 0x00)

    def test_os_buffered_input_never_matches_after_reset(self):
        for drain in (True, False):
            with self.subTest(drain=drain):
                device, host = self.ready()
                txid = host.send(b"\x10\xab")
                device.dispatch()
                host.os_queue.append(device.deliver())  # Sent, never read.
                host.completion_unknown()
                host.reset()
                if not drain:
                    stale = host.os_queue[0]
                self.assertTrue(device.run_reset())
                self.assertEqual(host.poll(), "ready")
                self.assertEqual(host.os_queue, [])
                self.assertEqual((txid, host.send(b"\x10", 1)), (0x0101, 0x0201))
                if not drain:  # Even undrained, the old epoch cannot match.
                    self.assertIsNone(host.receive(stale))
                    self.assertEqual((host.stale, host.faults), (1, []))
                device.dispatch()
                self.assertEqual(host.receive(device.deliver()), 0x00)

    def test_newer_minor_extensible_bits_ignored(self):
        report = bytearray(FEATURES["i2c-info"])
        report[1] |= 0x20  # Unknown feature bit.
        report[13] |= 0x10  # Unknown standard rate.
        report[17] |= 0x04  # Unknown line diagnostic.
        report[30] = 1  # Extension area.
        with self.assertRaises(ValueError):
            validate_info(bytes(report), 0x20)
        info = validate_info(bytes(report), 0x20, newer_minor=True)
        self.assertEqual((info["features"], info["std_clocks"], info["line_state"]),
                         (0x02, [100], 0x83))
        for index, value in ((2, 3), (14, 2), (11, 1)):  # state, topology, reset
            bad = bytearray(FEATURES["i2c-info"])
            bad[index] = value
            with self.subTest(index=index), self.assertRaises(ValueError):
                validate_info(bytes(bad), 0x20, newer_minor=True)

    def test_reset_changes_epoch_and_keeps_clock(self):
        device, host = self.ready("i2c1-info", 0x22)
        device.write_clock(100)
        self.assertEqual(host.send(b"\x10\xab"), 0x0101)
        device.dispatch()
        self.assertEqual(host.receive(device.deliver()), 0x00)
        device.receive_output(build(0x23, 1, b"\x10\xab", 0, epoch=1))
        device.dispatch()
        self.assertEqual(device.deliver()[3], 0x08)  # Immediate reuse.
        host.reset()
        device.run_reset()
        host.poll()
        self.assertEqual(validate_info(device.info(), 0x22)["clock"], 100)
        device.receive_output(build(0x23, 1, b"\x10\xab", 0, epoch=1))
        device.dispatch()  # The old epoch is rejected before the ID history.
        self.assertEqual(device.deliver()[3], 0x02)
        self.assertEqual(host.send(b"\x10\xab"), 0x0201)  # seq restarts.
        device.dispatch()
        self.assertEqual(host.receive(device.deliver()), 0x00)
        self.assertEqual(len(device.bus), 2)

    def test_reset_aborts_execution(self):
        device, host = self.ready()
        host.send(b"\x10\xab")
        device.dispatch(hold=True)
        host.completion_unknown()
        host.reset()
        self.assertTrue(device.run_reset())
        self.assertEqual((device.stops, device.deliver()), (1, None))

    def test_failed_cleanup_requires_another_reset(self):
        device = FakeChannel("i2c-info-inhibited")
        host = HostChannel(device)
        device.cleanup_ok = False
        host.reset()
        device.run_reset()
        self.assertEqual(host.poll(), "needs-reset")
        with self.assertRaises(RuntimeError):
            host.send(b"\x10")
        device.cleanup_ok = True
        host.reset()
        device.run_reset()
        self.assertEqual(host.poll(), "ready")

    def test_reset_cap_stops_after_second_inhibited_result(self):
        device = FakeChannel("i2c-info-inhibited")
        host = HostChannel(device)
        device.cleanup_ok = False
        for expected in ("needs-reset", "inhibited"):
            host.reset()
            device.run_reset()
            self.assertEqual(host.poll(), expected)
        with self.assertRaisesRegex(RuntimeError, "user action"):
            host.reset()
        device.cleanup_ok = True
        host.reset(explicit=True)
        device.run_reset()
        self.assertEqual(host.poll(), "ready")

    def test_bus_clear(self):
        device, host = self.ready("i2c1-info", 0x22)
        device.report[17], device.stuck_bits = 0x82, 5
        host.send(b"\x10")
        device.dispatch()
        self.assertEqual((host.receive(device.deliver()), device.bus), (0x07, []))
        host.reset()  # A plain reset never clocks the bus.
        device.run_reset()
        self.assertEqual((host.poll(), device.info()[17]), ("ready", 0x82))
        host.reset()
        device.write_reset(2)
        device.run_reset()
        self.assertEqual((host.poll(), device.info()[17]), ("ready", 0x83))
        host.send(b"\x10")
        device.dispatch()
        self.assertEqual(host.receive(device.deliver()), 0x00)

    def test_bus_clear_gives_up_after_nine_pulses(self):
        device, host = self.ready("i2c1-info", 0x22)
        device.report[17], device.stuck_bits = 0x82, 10
        host.reset()
        device.write_reset(2)
        device.run_reset()
        self.assertEqual(host.poll(), "ready")  # The reset itself completed.
        vector = FEATURES["i2c1-info-bus-clear-sda-still-low"]
        info = device.info()
        self.assertEqual(info[:12] + info[13:], vector[:12] + vector[13:])
        self.assertEqual(device.info()[17], 0x82)  # Report the stuck bus.
        host.send(b"\x10")
        device.dispatch()
        self.assertEqual((host.receive(device.deliver()), device.bus), (0x07, []))

    def test_bus_clear_rejected_without_capability_or_on_shared_bus(self):
        for name, report_id in (("i2c-info", 0x20),
                                ("i2c-info-shared-bus-clear", 0x20)):
            with self.subTest(name=name):
                device = FakeChannel(name, report_id)
                with self.assertRaises(ValueError):
                    device.write_reset(2)
                self.assertFalse(device.resetting)

    def test_unfenced_host_cannot_reset(self):
        device, host = self.ready()
        host.send(b"\x10")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            host.reset(fenced=False)
        with self.assertRaises(RuntimeError):
            host.send(b"\x10")

    def test_clock_writes(self):
        device, _ = self.ready("i2c1-info", 0x22)
        device.write_clock(100)  # Listed in std_clocks.
        self.assertEqual(device.parsed["clock"], 100)
        with self.assertRaises(ValueError):
            device.write_clock(10)
        device.write_reset()
        with self.assertRaises(ValueError):
            device.write_clock(400)  # Resetting.
        device.run_reset()
        device.write_clock(400)
        self.assertEqual(device.parsed["clock"], 400)

    def test_acquisition(self):
        single = FEATURES["i2c-info"]
        monitored = FEATURES["i2c-info-monitored"]
        unmonitored = FEATURES["i2c-info-shared-unmonitored"]
        slow = bytearray(monitored)
        slow[9:11] = (1).to_bytes(2, "little")
        busy = "BUS_BUSY"
        for name, info, events, expected in (
            ("timed", single, [(0, "high"), (54, "acquire"), (55, "acquire")],
             [busy, "START"]),
            ("line low", single, [(0, "high"), (10, "low"), (20, "high"),
                                  (74, "acquire"), (75, "acquire")],
             [busy, "START"]),
            ("after own STOP", single, [(0, "high"), (55, "acquire"),
                                        (100, "own STOP"), (104, "acquire"),
                                        (105, "acquire")],
             ["START", busy, "START"]),
            ("unmonitored shared", unmonitored,
             [(0, "STOP"), (5000, "acquire")], [busy]),
            ("high is not idle", monitored, [(0, "high"), (500, "acquire")],
             [busy]),
            ("STOP restarts", monitored, [(0, "STOP"), (55, "STOP"),
                                          (55, "acquire"), (110, "acquire")],
             [busy, "START"]),
            ("peer START", monitored, [(0, "STOP"), (55, "peer START"),
                                       (55, "acquire")], [busy]),
            ("lost tracking", monitored, [(0, "STOP"), (60, "sleep"),
                                          (61, "high"), (200, "acquire"),
                                          (201, "quiescent reset"),
                                          (256, "acquire")], [busy, "START"]),
            ("slow clock guard", bytes(slow), [(0, "quiescent reset"),
                                               (1004, "acquire"),
                                               (1005, "acquire")],
             [busy, "START"]),
        ):
            with self.subTest(name=name):
                self.assertEqual(acquisition_trace(info, events), expected)


if __name__ == "__main__":
    unittest.main()
