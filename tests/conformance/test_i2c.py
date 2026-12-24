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
FEATURE_WRITES = {c["name"]: c for c in CORPUS["feature_writes"]}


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


def classify_feature_write(report: bytes, report_id: int) -> str:
    """Device-side check of an I²C Feature SET_REPORT: clock or reset."""
    if len(report) != 64 or report[0] != report_id:
        raise ValueError("Feature write length or ID")
    data = report[1:]
    clock = int.from_bytes(data[8:10], "little")
    reset = data[10]
    if any(data[:8]) or any(data[11:]) or reset > 1 or bool(clock) == bool(reset):
        raise ValueError("malformed Feature write")
    return "reset" if reset else "clock"


def retry_spi_handoff(request: bytes, response: bytes, *, clean: bool) -> bytes:
    """Model the SPI first-command DUPLICATE exception, not uncertain retries."""
    expected = request[:6] + b"\x01" + request[7:10] + b"\x00\x00\x08\x00"
    if not clean or response != expected:
        raise ValueError("unverified duplicate")
    current = int.from_bytes(request[8:10], "little")
    if not current:
        raise ValueError("zero ID")
    next_id = 1 if current == 65535 else current + 1
    return request[:8] + next_id.to_bytes(2, "little") + request[10:]


class FakeController:
    """Model valid writes and channel resets on the I²C 0 fixture."""

    def __init__(self, *, initialized: bool = True):
        self.inhibited = not initialized
        self.last_id = None
        self.writes = []
        self.pending = None
        self.stops = 0
        self.clock = FEATURES["i2c-info"][14:16]

    def info(self) -> bytes:
        report = bytearray(FEATURES["i2c-info"])
        report[14:16] = self.clock
        report[48] = int(self.inhibited)
        return bytes(report)

    def reset(self, *, executing: bool = False, cleanup_ok: bool = True) -> None:
        """Abort, discard the pending response and ID history; keep the clock."""
        if executing:
            self.stops += 1
        self.pending = None
        self.last_id = None
        self.inhibited = not cleanup_ok

    def deliver(self) -> bytes | None:
        response, self.pending = self.pending, None
        return response

    def submit(self, request: bytes, *, unsafe_stop: bool = False,
               hold: bool = False) -> bytes | None:
        command, txid = struct.unpack_from("<BH", request, 7)
        status = 0
        body = b""
        if txid == self.last_id:
            status = 0x08
        elif self.inhibited:
            status = 0x0A
        elif command in (0x10, 0x14):
            status = 0x03  # Retired, including I2C_SYNC.
        elif command == 0x15:
            self.writes.append(request[20:])
            if unsafe_stop:
                self.inhibited = True
                status = 0x15
        else:
            raise ValueError("unsupported fixture command")
        self.last_id = txid
        response = request[:6] + b"\x01" + request[7:10] + struct.pack(
            "<HBB", len(body), status, 0
        ) + body
        if hold:
            self.pending = response
            return None
        return response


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
    """Deterministic host model: schedule read starts and completions separately.

    Recovery is a channel reset followed by a fresh INFO read; there is no
    in-band barrier.
    """

    def __init__(self, report_id: int, *, reset_done: bool = False,
                 last_id: int = 0):
        self.report_id = report_id
        self.clock = None
        self.generation = 0
        self.state = "readback" if reset_done else "needs-reset"
        self.last_id = last_id
        self.outstanding = None

    def next_id(self) -> int:
        self.last_id = self.last_id % 65535 + 1
        return self.last_id

    def send(self) -> int:
        if self.state != "ready" or self.outstanding is not None:
            raise RuntimeError("channel isolated")
        self.outstanding = self.next_id()
        return self.outstanding

    def receive(self, response: bytes) -> int | None:
        """Accept only the outstanding request's result; drop anything else."""
        txid = int.from_bytes(response[8:10], "little")
        if self.outstanding is None or txid != self.outstanding:
            return None
        self.outstanding = None
        return response[12]

    def completion_unknown(self) -> None:
        self.generation += 1
        self.state = "needs-reset"
        self.clock = None

    def reset(self, *, fenced: bool = True) -> None:
        # Older Output must be unable to reach the device, and Input received
        # before the reset completes is discarded with the outstanding ID.
        self.generation += 1
        self.clock = None
        self.outstanding = None
        if not fenced:
            self.state = "needs-reset"
            raise RuntimeError("host I/O cannot be fenced")
        self.state = "readback"

    def failure(self, status: int) -> None:
        if status not in (0x0A, 0x15):
            raise ValueError("unexpected controller failure")
        self.generation += 1
        self.state = "inhibited" if status == 0x0A else "readback"
        self.clock = None

    def finish_read(self, generation: int, report: bytes) -> None:
        if generation != self.generation or self.state != "readback":
            return
        try:
            self.clock = validate_info(report, self.report_id)
        except ValueError:
            self.completion_unknown()
            raise
        self.generation += 1
        self.state = "inhibited" if report[48] == 1 else "ready"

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
        host = FakeSession(0x10, reset_done=True)
        sibling = FakeSession(0x11, reset_done=True)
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
        with self.assertRaises(RuntimeError):
            host.transfer(100)  # State 0 alone never ends recovery.
        host.reset()
        device.reset()
        host.finish_read(host.generation, device.info())
        self.assertEqual(host.transfer(100), ["TRANSFER"])

    def test_reset_feature_writes(self):
        for name, case in FEATURE_WRITES.items():
            with self.subTest(name=name):
                report = bytes.fromhex(case["report"])
                if case["expected"] == "accept":
                    self.assertEqual(classify_feature_write(report, 0x10), "reset")
                else:
                    with self.assertRaises(ValueError):
                        classify_feature_write(report, 0x10)
        clock = bytearray(64)
        clock[0], clock[9:11] = 0x10, b"\x90\x01"
        self.assertEqual(classify_feature_write(bytes(clock), 0x10), "clock")

    def test_retired_commands_are_unknown(self):
        device = FakeController()
        for name in ("retired-i2c-write", "retired-i2c-sync"):
            with self.subTest(name=name):
                case = CASES[name]
                self.assertEqual(case["bus"], [])
                device.last_id = None
                response = device.submit(bytes.fromhex(case["request"]))
                self.assertEqual(response.hex(), case["response"])
                self.assertEqual(response[12], 0x03)
        self.assertEqual(device.writes, [])

    def test_failed_initialization_and_inhibited_reset(self):
        device = FakeController(initialized=False)
        host = FakeSession(0x10)
        case = CASES["i2c-inhibited-request"]
        self.assertEqual(device.submit(bytes.fromhex(case["request"])).hex(),
                         case["response"])
        host.finish_read(host.generation, device.info())
        with self.assertRaises(RuntimeError):
            host.transfer(100)  # No reset yet after acquiring ownership.
        host.reset()
        device.reset(cleanup_ok=False)  # Completes, but stays inhibited.
        self.assertEqual(device.info(), FEATURES["i2c-info-inhibited"])
        host.finish_read(host.generation, device.info())
        self.assertEqual(host.state, "inhibited")
        with self.assertRaises(RuntimeError):
            host.transfer(100)
        host.reset()
        device.reset()  # Repeating a reset is always safe.
        host.finish_read(host.generation, device.info())
        self.assertEqual(host.transfer(100), ["TRANSFER"])
        self.assertEqual((device.writes, device.stops), ([], 0))

    def test_inhibited_readback_requires_another_reset(self):
        host = FakeSession(0x10)
        host.reset()
        generation = host.generation
        host.finish_read(generation, FEATURES["i2c-info-inhibited"])
        host.finish_read(generation, FEATURES["i2c-info"])  # Late, stale.
        host.finish_read(host.generation, FEATURES["i2c-info"])
        with self.assertRaises(RuntimeError):
            host.transfer(100)
        self.assertEqual(host.state, "inhibited")
        host.reset()
        host.finish_read(host.generation, FEATURES["i2c-info"])
        self.assertEqual(host.transfer(100), ["TRANSFER"])

    def test_reset_discards_pending_work_and_id_history(self):
        device = FakeController()
        sibling = FakeSession(0x11, reset_done=True)
        sibling.finish_read(0, FEATURES["i2c1-info"])
        host = FakeSession(0x10, reset_done=True, last_id=4)
        host.finish_read(0, device.info())
        request = bytes.fromhex(CASES["i2c-write"]["request"])
        self.assertEqual(host.send(), 5)
        self.assertIsNone(device.submit(request, hold=True))
        host.completion_unknown()  # Response lost or timed out.
        with self.assertRaises(RuntimeError):
            host.send()
        clock = device.info()[14:16]
        host.reset()
        device.reset(executing=True)
        self.assertEqual(device.stops, 1)
        self.assertIsNone(device.deliver())  # No Input for pre-reset work.
        self.assertEqual(device.info()[14:16], clock)  # Reset keeps the clock.
        host.finish_read(host.generation, device.info())
        self.assertEqual(host.send(), 6)  # A new ID, never a replay.
        self.assertEqual(device.writes, [b"\x10\xab"])
        self.assertEqual(device.submit(request)[12], 0x00)  # History cleared.
        self.assertEqual(sibling.transfer(400), ["TRANSFER"])

    def test_reset_requires_fenced_host_io(self):
        host = FakeSession(0x10, reset_done=True, last_id=4)
        host.finish_read(0, FEATURES["i2c-info"])
        host.send()
        with self.assertRaisesRegex(RuntimeError, "fenced"):
            host.reset(fenced=False)
        host.finish_read(host.generation, FEATURES["i2c-info"])
        with self.assertRaises(RuntimeError):
            host.transfer(100)
        self.assertEqual(host.state, "needs-reset")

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

    def test_spi_handoff_duplicate_requires_definitive_result(self):
        # An I²C channel reset clears ID history, so only SPI can collide.
        request = bytes.fromhex(CASES["spi-two-bytes"]["request"])
        duplicate = bytes.fromhex("4f48425000000120020000000800")
        resubmitted = retry_spi_handoff(request, duplicate, clean=True)
        self.assertEqual(resubmitted, request[:8] + b"\x03\x00" + request[10:])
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
                    retry_spi_handoff(request, reply, clean=clean)
        wrap_request = request[:8] + b"\xff\xff" + request[10:]
        wrap_response = duplicate[:8] + b"\xff\xff" + duplicate[10:]
        self.assertEqual(
            retry_spi_handoff(wrap_request, wrap_response, clean=True)[8:10],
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
        session = FakeSession(0x11, reset_done=True)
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

    def test_unknown_owner_stale_input_and_late_read(self):
        session = FakeSession(0x10)
        sibling = FakeSession(0x11, reset_done=True)
        sibling.finish_read(0, FEATURES["i2c1-info"])
        info = FEATURES["i2c-info"]
        session.finish_read(0, info)
        with self.assertRaises(RuntimeError):
            session.transfer(100)  # Exclusive open does not prove idle.
        before_reset = session.generation
        session.reset()
        old = bytes.fromhex(CASES["i2c-write"]["response"])  # Previous owner.
        self.assertIsNone(session.receive(old))
        session.finish_read(before_reset, info)  # Read began before reset.
        with self.assertRaises(RuntimeError):
            session.transfer(100)
        self.assertEqual(sibling.transfer(400), ["TRANSFER"])
        session.finish_read(session.generation, info)
        txid = session.send()
        response = old[:8] + txid.to_bytes(2, "little") + old[10:]
        self.assertIsNone(session.receive(old[:8] + b"\x00\x00" + old[10:]))
        self.assertEqual(session.receive(response), 0x00)

    def test_interrupted_reset_is_repeated(self):
        device = FakeController()
        session = FakeSession(0x10)
        session.reset()
        stalled = session.generation  # Reset or its readback timed out.
        session.reset()
        device.reset()
        device.reset()
        session.finish_read(stalled, device.info())
        with self.assertRaises(RuntimeError):
            session.transfer(100)
        session.finish_read(session.generation, device.info())
        self.assertEqual(session.transfer(100), ["TRANSFER"])
        self.assertEqual((device.writes, device.stops), ([], 0))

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
