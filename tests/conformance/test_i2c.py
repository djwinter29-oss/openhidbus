"""Hardware-free checks for the OHBP development profile, not a host driver."""

import json
import struct
import unittest
from pathlib import Path


CORPUS = json.loads(
    Path(__file__).with_name("ohbp-development.json").read_text(encoding="utf-8")
)
CASES = {c["name"]: c for c in CORPUS["cases"]}
FEATURES = {
    c["name"]: bytes.fromhex(c["report"])
    for c in CORPUS["feature_cases"]
    if c["fixture"].startswith("i2c")
}


def validate_info(report: bytes, report_id: int) -> int:
    if len(report) != 64:
        raise ValueError("Feature length")
    rid, rid_copy, flags, count, capacity, w, r, gap, budget, clock = (
        struct.unpack_from("<4B6H", report)
    )
    if rid != report_id or rid_copy != report_id or flags & ~15 or not 1 <= count <= 16:
        raise ValueError("Feature header")
    if not (0 < w <= 65515 and 0 < r <= 65521 and capacity >= max(w, r) and gap):
        raise ValueError("limits")
    rates = struct.unpack_from(f"<{count}H", report, 16)
    if any(report[16 + 2 * count:48]) or report[48] not in (0, 1) or any(report[49:]):
        raise ValueError("padding or extension")
    if not 1 <= rates[0] <= rates[-1] <= 1000 or clock not in rates:
        raise ValueError("clock")
    if any(a >= b for a, b in zip(rates, rates[1:])):
        raise ValueError("rate order")
    ten_bit = bool(flags & 1)
    longest = max(w + (2 if ten_bit else 1), r + (3 if ten_bit else 1))
    if flags & 2:
        longest = w + r + (3 if ten_bit else 2)
    if budget * rates[0] < 9 * longest:
        raise ValueError("execution budget")
    return clock


def retry_clean_handoff(request: bytes, response: bytes, *, clean: bool) -> bytes:
    """Model the first-command DUPLICATE exception, not uncertain retries."""
    expected = request[:6] + b"\x01" + request[7:10] + b"\x00\x00\x08\x00"
    if not clean or response != expected:
        raise ValueError("unverified duplicate")
    current = int.from_bytes(request[8:10], "little")
    if not current:
        raise ValueError("zero ID")
    next_id = 1 if current == 65535 else current + 1
    return request[:8] + next_id.to_bytes(2, "little") + request[10:]


class FakeController:
    """Model valid write and SYNC requests on the I²C 0 fixture."""

    def __init__(self, *, initialized: bool = True):
        self.inhibited = not initialized
        self.last_id = None
        self.writes = []

    def info(self) -> bytes:
        report = bytearray(FEATURES["i2c-info"])
        report[48] = int(self.inhibited)
        return bytes(report)

    def submit(self, request: bytes, *, unsafe_stop: bool = False) -> bytes:
        command, txid = struct.unpack_from("<BH", request, 7)
        status = 0
        body = b""
        if txid == self.last_id:
            status = 0x08
        elif self.inhibited:
            status = 0x0A
        elif command == 0x14:
            body = request[14:]
        elif command == 0x15:
            self.writes.append(request[20:])
            if unsafe_stop:
                self.inhibited = True
                status = 0x15
        else:
            raise ValueError("unsupported fixture command")
        self.last_id = txid
        return request[:6] + b"\x01" + request[7:10] + struct.pack(
            "<HBB", len(body), status, 0
        ) + body


def acquisition_trace(info: bytes, single_master: bool,
                      events: list[tuple[int, str]]) -> list[str]:
    """Unknown-history acquisition, in us, with a 5 us fixture bus-free time."""
    validate_info(info, 0x10)
    rate = int.from_bytes(info[16:18], "little")
    guard = max(50, (1000 + rate - 1) // rate)
    monitored = bool(info[2] & 8)
    high_since = None
    trace = []
    for now, event in events:
        if event in ("sleep", "peer START", "low"):
            high_since = None
        elif event in ("STOP", "quiescent reset"):
            high_since = now
        elif event == "high":
            if single_master and high_since is None:
                high_since = now
        elif event == "acquire":
            if ((single_master or monitored) and high_since is not None
                    and now - high_since >= 5 + guard):
                trace.append("START")
                break
            trace.append("BUS_BUSY")
        else:
            raise ValueError(event)
    return trace


class FakeSession:
    """Deterministic host model: schedule read starts and completions separately."""

    def __init__(self, report_id: int, *, clean: bool = False):
        self.report_id = report_id
        self.clock = None
        self.generation = 0
        self.state = "readback" if clean else "quarantine"
        self.pending = b""
        self.expected = b""

    def invalidate(self) -> None:
        self.generation += 1
        self.state = "quarantine"
        self.clock = None
        self.pending = b""
        self.expected = b""

    def sync(self, request: bytes) -> None:
        self.invalidate()
        self.expected = request[:6] + b"\x01" + request[7:]

    def receive(self, fragment: bytes) -> None:
        # The SYNC fixture uses 19-byte Input reports, hence two fragments.
        if self.state != "quarantine" or len(fragment) != 19:
            raise ValueError("unexpected recovery input")
        if fragment[0] != self.report_id:
            return  # Another channel's report; routed to its own assembly.
        if not self.expected or fragment[1:3] != self.expected[8:10]:
            self.pending = b""
            return
        offset = int.from_bytes(fragment[3:5], "little")
        if offset == 0:
            self.pending = fragment[5:]
            if self.pending[12] and self.pending[:10] == self.expected[:10]:
                self.invalidate()
                raise ValueError("SYNC error")
        elif offset == 14 and self.pending:
            message = self.pending + fragment[5:]
            self.pending = b""
            if message == self.expected.ljust(28, b"\0"):
                self.generation += 1
                self.state = "sync-readback"
        else:
            self.pending = b""

    def failure(self, status: int) -> None:
        if status not in (0x0A, 0x15):
            raise ValueError("unexpected controller failure")
        self.generation += 1
        self.state = "inhibited" if status == 0x0A else "readback"
        self.clock = None

    def finish_read(self, generation: int, report: bytes) -> None:
        if generation != self.generation or self.state == "quarantine":
            return
        try:
            self.clock = validate_info(report, self.report_id)
        except ValueError:
            self.invalidate()
            raise
        self.generation += 1
        if report[48] == 1:
            if self.state == "sync-readback":
                self.invalidate()
            else:
                self.state = "inhibited"
        else:
            self.state = "ready"

    def transfer(self, rate: int) -> list[str]:
        if self.state != "ready":
            raise RuntimeError("channel isolated")
        commands = []
        if self.clock != rate:
            commands.append("SET_CONFIG")
            self.generation += 1
            self.clock = rate
        return commands + ["TRANSFER"]


class I2CChecks(unittest.TestCase):
    def test_controller_state_and_multi_master_capability(self):
        report = bytearray(FEATURES["i2c-info"])
        report[2] |= 1 << 3
        report[48] = 0
        self.assertEqual(validate_info(report, 0x10), 100)
        report[48] = 1
        self.assertEqual(validate_info(report, 0x10), 100)
        report[48] = 2
        with self.assertRaises(ValueError):
            validate_info(report, 0x10)
        report[48] = 0
        report[2] |= 1 << 4
        with self.assertRaises(ValueError):
            validate_info(report, 0x10)

    def test_unsafe_stop_and_late_health_snapshot(self):
        device = FakeController()
        host = FakeSession(0x10, clean=True)
        sibling = FakeSession(0x11, clean=True)
        sibling.finish_read(0, FEATURES["i2c1-info"])
        host.finish_read(0, device.info())
        old = host.generation, device.info()
        self.assertEqual(host.transfer(100), ["TRANSFER"])
        case = CASES["i2c-stop-unsafe-cleanup"]
        response = device.submit(bytes.fromhex(case["request"]), unsafe_stop=True)
        self.assertEqual(response.hex(), case["response"])
        host.failure(response[12])
        host.finish_read(*old)
        with self.assertRaises(RuntimeError):
            host.transfer(100)
        self.assertEqual(device.info(), FEATURES["i2c-info-inhibited"])
        host.finish_read(host.generation, device.info())
        self.assertEqual(host.state, "inhibited")
        case = CASES["i2c-inhibited-request"]
        response = device.submit(bytes.fromhex(case["request"]))
        self.assertEqual(response.hex(), case["response"])
        self.assertEqual(device.writes, [b"\x10\xab"])
        host.failure(response[12])
        host.finish_read(*old)
        self.assertEqual(host.state, "inhibited")
        self.assertEqual(sibling.transfer(400), ["TRANSFER"])
        device.inhibited = False  # Local cleanup established safe resume.
        host.finish_read(host.generation, device.info())
        self.assertEqual(host.transfer(100), ["TRANSFER"])

    def test_failed_initialization_and_inhibited_sync(self):
        device = FakeController(initialized=False)
        host = FakeSession(0x10)
        case = CASES["i2c-inhibited-sync"]
        request = bytes.fromhex(case["request"])
        host.sync(request)
        self.assertEqual(device.submit(request).hex(), case["response"])
        with self.assertRaisesRegex(ValueError, "SYNC error"):
            host.receive(bytes.fromhex(case["input"][0]))
        self.assertEqual(device.submit(request)[12], 0x08)
        self.assertEqual(device.writes, [])
        for initialized in (False, True):
            device = FakeController(initialized=initialized)  # Re-enumeration.
            self.assertEqual(device.info()[48], int(not initialized))
            host.finish_read(host.generation, device.info())
            self.assertEqual(host.state, "quarantine")

    def test_inhibited_readback_requires_another_barrier(self):
        host = FakeSession(0x10)
        case = CASES["i2c-sync"]
        host.sync(bytes.fromhex(case["request"]))
        for fragment in case["input"]:
            host.receive(bytes.fromhex(fragment))
        host.finish_read(host.generation, FEATURES["i2c-info-inhibited"])
        host.finish_read(host.generation, FEATURES["i2c-info"])
        with self.assertRaises(RuntimeError):
            host.transfer(100)
        self.assertEqual(host.state, "quarantine")

    def test_acquisition_boundaries(self):
        shared = FEATURES["i2c-info-monitored"]
        basic = FEATURES["i2c-info"]
        slow = bytearray(shared)
        struct.pack_into("<HH", slow, 14, 1, 1)
        busy = "BUS_BUSY"
        for info, single, events, expected in (
            (bytes(slow), False, [(0, "quiescent reset"), (1004, "acquire"),
                                  (1005, "acquire")], [busy, "START"]),
            (shared, False, [(0, "high"), (500, "acquire")], [busy]),
            (basic, False, [(0, "STOP"), (100, "acquire")], [busy]),
            (basic, True, [(0, "high"), (54, "acquire"), (55, "acquire")],
             [busy, "START"]),
            (shared, True, [(0, "high"), (55, "acquire")], ["START"]),
            (shared, False, [(0, "STOP"), (55, "STOP"), (55, "acquire"),
                             (110, "acquire")], [busy, "START"]),
            (shared, False, [(0, "STOP"), (55, "peer START"), (55, "acquire")],
             [busy]),
            (shared, False, [(0, "STOP"), (60, "sleep"), (61, "high"),
                             (200, "acquire"), (201, "quiescent reset"),
                             (256, "acquire")], [busy, "START"]),
        ):
            with self.subTest(single=single, events=events):
                self.assertEqual(acquisition_trace(info, single, events), expected)

    def test_ten_bit_capability_combinations(self):
        self.assertEqual(FEATURES["i2c1-info"][2] & 7, 7)
        for name, write_len, read_len, received in (
            ("i2c-ten-bit-probe", 0, 0, b""),
            ("i2c-ten-bit-combined", 1, 2, b"\xab\xcd"),
        ):
            with self.subTest(name=name):
                case = CASES[name]
                request = bytes.fromhex(case["request"])
                response = bytes.fromhex(case["response"])
                self.assertEqual(struct.unpack_from("<3H", request, 14),
                                 (0x82AB, write_len, read_len))
                self.assertEqual(len(request), 20 + write_len)
                self.assertEqual(response[:6], request[:6])
                self.assertEqual(response[6:10], b"\x01" + request[7:10])
                self.assertEqual(response[10:], struct.pack("<HH", read_len, 0) + received)

    def test_clean_handoff_duplicate_requires_definitive_result(self):
        request = bytes.fromhex(CASES["i2c-write"]["request"])
        duplicate = bytes.fromhex("4f48425000000115050000000800")
        resubmitted = retry_clean_handoff(request, duplicate, clean=True)
        self.assertEqual(resubmitted, request[:8] + b"\x06\x00" + request[10:])
        for reply, clean in (
            (b"", True),
            (duplicate[:-1], True),
            (duplicate[:7] + b"\x03" + duplicate[8:], True),
            (duplicate[:8] + b"\x06" + duplicate[9:], True),
            (duplicate + b"\x00", True),
            (duplicate, False),
        ):
            with self.subTest(reply=reply, clean=clean):
                with self.assertRaises(ValueError):
                    retry_clean_handoff(request, reply, clean=clean)
        wrap_request = request[:8] + b"\xff\xff" + request[10:]
        wrap_response = duplicate[:8] + b"\xff\xff" + duplicate[10:]
        self.assertEqual(
            retry_clean_handoff(wrap_request, wrap_response, clean=True)[8:10],
            b"\x01\x00",
        )

    def test_stop_failure_vectors(self):
        timeout = CASES["i2c-stop-timeout"]
        unsafe = CASES["i2c-stop-unsafe-cleanup"]
        for case in (timeout, unsafe):
            request = bytes.fromhex(case["request"])
            response = bytes.fromhex(case["response"])
            self.assertEqual(response[:6], request[:6])
            self.assertEqual(response[6:10], b"\x01" + request[7:10])
            self.assertEqual(len(request), 14 + int.from_bytes(request[10:12], "little"))
            self.assertEqual(len(response), 14 + int.from_bytes(response[10:12], "little"))
        self.assertEqual(
            bytes.fromhex(timeout["response"])[10:],
            bytes.fromhex("0400130002000000"),
        )
        self.assertEqual(
            bytes.fromhex(unsafe["response"])[10:],
            bytes.fromhex("00001500"),
        )
        self.assertIn("STOP stalled", timeout["bus"][0])
        self.assertIn("unsafe cleanup", unsafe["bus"][0])

    def test_feature_vectors(self):
        for case in CORPUS["feature_cases"]:
            name = case["name"]
            if name not in FEATURES:
                continue
            with self.subTest(name=name):
                report_id = 0x11 if case["fixture"] == "i2c1" else 0x10
                if case["expected"] == "accept":
                    validate_info(FEATURES[name], report_id)
                else:
                    with self.assertRaises(ValueError):
                        validate_info(FEATURES[name], report_id)

    def test_slowest_rate_and_address_phases(self):
        report = bytearray(FEATURES["i2c-info-impossible-budget"])
        with self.assertRaisesRegex(ValueError, "execution budget"):
            validate_info(report, 0x10)
        report[2] = 0
        struct.pack_into("<H", report, 12, 300)
        validate_info(report, 0x10)  # Separate maxima, not their sum.
        report[2] = 3
        struct.pack_into("<H", report, 12, 465)
        with self.assertRaisesRegex(ValueError, "execution budget"):
            validate_info(report, 0x10)  # Ten-bit combined needs 4653 clocks.
        struct.pack_into("<H", report, 12, 466)
        validate_info(report, 0x10)

    def test_overlapping_snapshot_and_shared_clock(self):
        session = FakeSession(0x11, clean=True)
        old = FEATURES["i2c1-info"]
        session.finish_read(0, old)
        generation = session.generation
        case = CASES["i2c1-set-clock"]
        new = bytes.fromhex(case["request"])[14:]
        self.assertEqual(bytes.fromhex(case["response"])[14:], new)
        committed = old[:14] + new + old[16:]
        self.assertEqual(committed, FEATURES["i2c1-info-after-set"])
        for torn in (old[:15] + committed[15:], committed[:15] + old[15:]):
            with self.assertRaisesRegex(ValueError, "clock"):
                validate_info(torn, 0x11)
        self.assertEqual(session.transfer(100), ["SET_CONFIG", "TRANSFER"])
        session.finish_read(generation, old)
        self.assertEqual(session.transfer(100), ["TRANSFER"])
        self.assertEqual(session.transfer(400), ["SET_CONFIG", "TRANSFER"])

    def test_unknown_owner_stale_echo_and_late_read(self):
        session = FakeSession(0x10)
        sibling = FakeSession(0x11, clean=True)
        sibling.finish_read(0, FEATURES["i2c1-info"])
        info = FEATURES["i2c-info"]
        session.finish_read(0, info)
        with self.assertRaises(RuntimeError):
            session.transfer(100)
        case = CASES["i2c-sync"]
        session.sync(bytes.fromhex(case["request"]))
        first, last = map(bytes.fromhex, case["input"])
        session.receive(first)
        session.receive(last[:5] + b"stale!!!" + last[13:])
        self.assertEqual(sibling.transfer(400), ["TRANSFER"])
        self.assertEqual(session.state, "quarantine")
        before_echo = session.generation
        session.receive(first)
        session.receive(b"\x11" + last[1:])  # Interleaved I²C 1 Input.
        self.assertEqual(session.state, "quarantine")
        session.receive(last)
        session.finish_read(before_echo, info)
        with self.assertRaises(RuntimeError):
            session.transfer(100)
        session.finish_read(session.generation, info)
        self.assertEqual(session.transfer(100), ["TRANSFER"])

    def test_duplicate_and_interrupted_recovery(self):
        session = FakeSession(0x10)
        case = CASES["i2c-sync"]
        request = bytes.fromhex(case["request"])
        session.sync(request)
        duplicate = bytes.fromhex("10060000004f48425000000114060000000800")
        with self.assertRaisesRegex(ValueError, "SYNC error"):
            session.receive(duplicate)
        session.sync(request[:8] + b"\x07\x00" + request[10:14] + b"newtoken")
        for fragment in case["input"]:
            session.receive(bytes.fromhex(fragment))
        session.invalidate()  # Deadline expired without the new echo.
        session.receive(bytes.fromhex("10070000004f48425000000114070008000000"))
        session.receive(bytes.fromhex("1007000e00") + b"newtoken" + bytes(6))
        session.finish_read(session.generation, FEATURES["i2c-info"])
        with self.assertRaises(RuntimeError):
            session.transfer(100)

    def test_fragmented_exchanges(self):
        for case in CASES.values():
            if not case["fixture"].startswith("i2c") or "report_sizes" not in case:
                continue
            rid = 0x11 if case["fixture"] == "i2c1" else 0x10
            for direction, field in (("output", "request"), ("input", "response")):
                with self.subTest(case=case["name"], direction=direction):
                    message = bytes.fromhex(case[field])
                    size = case["report_sizes"][direction]
                    reports = []
                    for offset in range(0, len(message), size - 5):
                        header = struct.pack("<B2sH", rid, message[8:10], offset)
                        data = message[offset:offset + size - 5]
                        reports.append((header + data).ljust(size, b"\0").hex())
                    self.assertEqual(reports, case[direction])


if __name__ == "__main__":
    unittest.main()
