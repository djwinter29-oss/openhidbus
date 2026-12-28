# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-free checks of the SPI and Device Identity vectors, not a host driver."""

import json
import struct
import unittest
from pathlib import Path


CORPUS = json.loads(
    Path(__file__).with_name("ohbp-development.json").read_text(encoding="utf-8")
)
FEATURES = {c["name"]: c for c in CORPUS["feature_cases"]}
SPI_FEATURES = {n: bytes.fromhex(c["report"]) for n, c in FEATURES.items()
                if c["fixture"].startswith("spi")}
FEATURE_WRITES = {c["name"]: c for c in CORPUS["feature_writes"]
                  if c["fixture"].startswith("spi")}
SPI_CASES = {c["name"]: c for c in CORPUS["spi_cases"]}

FIXTURES = {"spi": ("spi-info", 0x40), "spi1": ("spi1-info", 0x42)}
# Rates each fixture controller can produce, highest first.
PRODUCIBLE_HZ = {0x40: (250_000, 1_000_000),
                 0x42: (500_000, 1_000_000, 2_000_000, 8_000_000)}
REPORT = 64
DISCARD = "discard"
EXECUTED = {0x00, 0x13, 0x14, 0x15}
PROGRESS = {0x13, 0x14}
KNOWN = {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x08, 0x0A} | EXECUTED
TX, RX = 0x10, 0x20


def validate_identity(report: bytes, *, implemented=((0, 0),)) -> dict:
    """Host-side validation of the Device Identity report (Feature 0x01)."""
    if len(report) != REPORT or report[0] != 0x01:
        raise ValueError("Feature length or ID")
    d = report[1:]
    if d[0:4] != b"OHBP":
        raise ValueError("product_id")
    version = (d[12], d[13])
    if version not in implemented:
        raise ValueError("protocol version")
    for name in (d[17:33], d[33:49]):
        end = name.find(0)
        text = name if end < 0 else name[:end]
        if any(not 0x20 <= c <= 0x7E for c in text) or (end >= 0 and any(name[end:])):
            raise ValueError("name")
    i2c, spi = d[49], d[50]
    if i2c > 8 or spi > 8 or not i2c + spi:
        raise ValueError("counts")
    if any(d[51:]):
        raise ValueError("reserved")
    return {"version": version, "i2c": i2c, "spi": spi}


def validate_spi_info(report: bytes, report_id: int, *,
                      newer_minor: bool = False) -> dict:
    """Host-side validation of SPI INFO (Feature 0x40 + 2i)."""
    if len(report) != REPORT or report[0] != report_id:
        raise ValueError("Feature length or ID")
    d = report[1:]
    features, state = d[0], d[1]
    (max_exchange,) = struct.unpack_from("<H", d, 2)
    cs_count, cs_high = d[4], d[5]
    (operation_ms,) = struct.unpack_from("<H", d, 6)
    (data_report_size,) = struct.unpack_from("<H", d, 8)
    reset = d[10]
    (epoch,) = struct.unpack_from("<I", d, 11)
    clock_hz, min_hz, max_hz = struct.unpack_from("<3I", d, 16)
    transactions, faults = struct.unpack_from("<2I", d, 40)
    if newer_minor:
        features &= 0xF1
    if (features & 0x0E or state > 2 or reset
            or data_report_size != REPORT
            or (not newer_minor and any(d[15:16] + d[28:40] + d[48:]))):
        raise ValueError("reserved")
    if not features & 0xF0:
        raise ValueError("no mode")
    if not 0 < max_exchange <= REPORT - 11:
        raise ValueError("limits")
    if not 1 <= cs_count <= 8 or cs_high >> cs_count:
        raise ValueError("selects")
    if not operation_ms:
        raise ValueError("timing")
    if not 0 < min_hz <= clock_hz <= max_hz:
        raise ValueError("clock range")
    if operation_ms * min_hz < 8000 * max_exchange:
        raise ValueError("execution budget")
    return {
        "features": features, "state": state, "max_exchange": max_exchange,
        "cs_count": cs_count, "cs_high": cs_high, "operation_ms": operation_ms,
        "epoch": epoch, "clock_hz": clock_hz, "min_hz": min_hz, "max_hz": max_hz,
        "transactions": transactions, "faults": faults,
    }


def classify_feature_write(report: bytes, report_id: int,
                           info: dict | None = None) -> str:
    """Device-side shape check of an SPI Feature SET_REPORT: clock or reset."""
    if len(report) != REPORT or report[0] != report_id:
        raise ValueError("Feature write length or ID")
    data = report[1:]
    clock = int.from_bytes(data[16:20], "little")
    reset = data[10]
    if (any(data[:10]) or any(data[11:16]) or any(data[20:]) or reset > 1
            or bool(clock) == bool(reset)):
        raise ValueError("malformed Feature write")  # Includes reset 2.
    if clock and info and clock < info["min_hz"]:
        raise ValueError("stall: ceiling below min_hz")
    return "reset" if reset else "clock"


def check_request(report: bytes, info: dict, last_id: int | None):
    """Device processing order for an SPI Output report: status, DISCARD or None."""
    if len(report) != REPORT:
        return DISCARD
    seq, epoch, cmd, flags, cs, count = struct.unpack_from("<BIBBBH", report, 1)
    data = report[11:]
    if seq == 0 or info["state"] == 2:
        return DISCARD
    if epoch != info["epoch"]:
        return 0x02
    if seq | epoch << 8 == last_id:
        return 0x08
    if cmd != 0x40:
        return 0x03  # Including I2C_TRANSFER 0x20 and retired codes.
    payload = count if flags & TX else 1  # TX clear: one fill byte.
    if payload > len(data) or flags & 0xC0 or any(data[payload:]):
        return 0x01
    if not count or not flags & (TX | RX) or cs >= info["cs_count"]:
        return 0x05
    features = info["features"]
    if (not features >> (4 + (flags & 3)) & 1 or (flags & 4 and not features & 1)
            or bool(flags & 8) != bool(info["cs_high"] >> cs & 1)):
        return 0x04
    if count > info["max_exchange"]:
        return 0x06
    if info["state"] == 1:
        return 0x0A
    return None


def check_response(request: bytes, response: bytes) -> int:
    """Host-side structural checks of a response to a validated SPI request."""
    if len(response) != REPORT or response[:6] != request[:6]:
        raise ValueError("report ID or transaction ID")
    if response[7:9] != request[7:9]:
        raise ValueError("flags or cs not echoed")
    status = response[6]
    (count,) = struct.unpack_from("<H", response, 9)
    (requested,) = struct.unpack_from("<H", request, 9)
    data = response[11:]
    if status not in KNOWN:
        raise ValueError("impossible SPI status")
    if status == 0x00:
        received = count if request[7] & RX else 0
        if count != requested or received > len(data) or any(data[received:]):
            raise ValueError("OK count, body or padding")
        return status
    if any(data):
        raise ValueError("error with data")
    if status in PROGRESS:
        if count != 0xFFFF and count > requested:
            raise ValueError("progress")
    elif count:
        raise ValueError("count on an error without progress")
    return status


def build(report_id: int, seq: int, payload: bytes, flags: int = TX | RX,
          cs: int = 0, *, epoch: int = 0, count: int | None = None) -> bytes:
    """``payload`` is the TX bytes, or the single fill byte when TX is clear."""
    count = len(payload) if count is None else count
    report = struct.pack("<BBIBBBH", report_id, seq, epoch, 0x40, flags, cs, count)
    return (report + payload).ljust(REPORT, b"\0")


class FakeSpiChannel:
    """Device model of one SPI channel with clock ceiling and channel reset."""

    def __init__(self, info_name: str = "spi-info", report_id: int = 0x40):
        self.report = bytearray(SPI_FEATURES[info_name])
        self.report_id = report_id
        self.last_id = None
        self.out_buffer = []
        self.in_queue = []
        self.executing = None
        self.resetting = False
        self.cleanup_ok = True
        self.selected = None  # Asserted select index, or None.
        self.bus = []

    @property
    def parsed(self) -> dict:
        return validate_spi_info(bytes(self.report), self.report_id)

    def idle(self) -> bool:
        return not (self.resetting or self.executing or self.in_queue)

    def receive_output(self, report: bytes) -> None:
        self.out_buffer.append(report)

    def dispatch(self, *, hold: bool = False) -> None:
        report = self.out_buffer.pop(0)
        if not self.idle():
            return
        status = check_request(report, self.parsed, self.last_id)
        if status == DISCARD:
            return
        if status not in (0x02, 0x08):
            self.last_id = int.from_bytes(report[1:6], "little")
        header = report[:6]
        if status is None:
            count = int.from_bytes(report[9:11], "little")
            flags = report[7]
            tx = report[11:11 + count] if flags & TX else report[11:12] * count
            self.selected = report[8]
            self.bus.append((report[8], flags, tx))
            if hold:
                self.executing = header
                return
            self.selected = None
            received = bytes(range(0xA0, 0xA0 + count)) if flags & RX else b""
            response = header + b"\x00" + report[7:11] + received
        else:
            response = header + bytes([status]) + report[7:9]
        self.in_queue.append(response.ljust(REPORT, b"\0"))

    def deliver(self) -> bytes | None:
        return self.in_queue.pop(0) if self.in_queue else None

    def write_clock(self, ceiling_hz: int) -> None:
        report = bytearray(REPORT)
        report[0] = self.report_id
        report[17:21] = ceiling_hz.to_bytes(4, "little")
        info = self.parsed
        classify_feature_write(bytes(report), self.report_id, info)
        if not self.idle() or info["state"] != 0:
            raise ValueError("stall: channel not Idle and operational")
        committable = [hz for hz in PRODUCIBLE_HZ[self.report_id]
                       if info["min_hz"] <= hz <= info["max_hz"]]
        rates = [hz for hz in committable if hz <= ceiling_hz]
        self.report[17:21] = max(rates).to_bytes(4, "little")

    def write_reset(self, value: int = 1) -> None:
        report = bytearray(REPORT)
        report[0], report[11] = self.report_id, value
        classify_feature_write(bytes(report), self.report_id)
        self.resetting = True
        self.report[2] = 2
        self.out_buffer.clear()

    def run_reset(self) -> bool:
        if not self.resetting:
            return False
        if self.executing:
            self.executing = None  # Stop clocking.
        self.selected = None  # Deassert before anything else.
        self.in_queue.clear()
        self.last_id = None
        self.report[2] = 0 if self.cleanup_ok else 1
        epoch = int.from_bytes(self.report[12:16], "little") + 1
        if epoch > 0xFFFFFFFF:
            raise AssertionError("epoch exhausted")
        self.report[12:16] = epoch.to_bytes(4, "little")
        self.resetting = False
        return True


class SpiVectors(unittest.TestCase):
    def test_identity_vectors(self):
        for name, case in FEATURES.items():
            if not case["fixture"].startswith("adapter"):
                continue
            with self.subTest(name=name):
                report = bytes.fromhex(case["report"])
                if case["expected"] == "accept":
                    validate_identity(report)
                else:
                    with self.assertRaises(ValueError):
                        validate_identity(report)

    def test_identity_wire_example(self):
        info = validate_identity(bytes.fromhex(FEATURES["adapter-discovery"]["report"]))
        self.assertEqual(info, {"version": (0, 0), "i2c": 2, "spi": 2})

    def test_info_vectors(self):
        for name, report in SPI_FEATURES.items():
            case = FEATURES[name]
            with self.subTest(name=name):
                report_id = FIXTURES[case["fixture"]][1]
                newer = case.get("newer_minor", False)
                if case["expected"] == "accept":
                    validate_spi_info(report, report_id, newer_minor=newer)
                else:
                    with self.assertRaises(ValueError):
                        validate_spi_info(report, report_id, newer_minor=newer)

    def test_info_wire_example(self):
        info = validate_spi_info(SPI_FEATURES["spi1-info"], 0x42)
        self.assertEqual(
            (info["features"], info["cs_high"], info["clock_hz"], info["min_hz"],
             info["max_hz"]), (0xF1, 0x02, 2_000_000, 500_000, 8_000_000))

    def test_feature_writes(self):
        for name, case in FEATURE_WRITES.items():
            with self.subTest(name=name):
                report_id = FIXTURES[case["fixture"]][1]
                report = bytes.fromhex(case["report"])
                info = validate_spi_info(
                    SPI_FEATURES[case.get("info", FIXTURES[case["fixture"]][0])], report_id)
                if case["expected"] == "accept":
                    expected = "reset" if report[11] else "clock"
                    self.assertEqual(classify_feature_write(report, report_id, info),
                                     expected)
                else:
                    with self.assertRaises(ValueError):
                        classify_feature_write(report, report_id, info)

    def test_exchange_vectors(self):
        for name, case in SPI_CASES.items():
            with self.subTest(name=name):
                default, report_id = FIXTURES[case["fixture"]]
                info = validate_spi_info(SPI_FEATURES[case.get("info", default)],
                                         report_id)
                request = bytes.fromhex(case["output"])
                self.assertEqual(request[0], report_id + 1)
                expected = check_request(request, info, case.get("last_id"))
                if case["input"] is None:
                    self.assertEqual((expected, case["bus"]), (DISCARD, []))
                    continue
                status = check_response(request, bytes.fromhex(case["input"]))
                if status in EXECUTED:
                    self.assertIsNone(expected)
                    self.assertTrue(case["bus"])
                else:
                    self.assertEqual((expected, case["bus"]), (status, []))

    def test_invalid_responses(self):
        request = bytes.fromhex(SPI_CASES["spi1-mode3-lsb-active-high"]["output"])
        good = bytes.fromhex(SPI_CASES["spi1-mode3-lsb-active-high"]["input"])
        check_response(request, good)

        def patched(index, value):
            return good[:index] + bytes([value]) + good[index + 1:]

        for label, response in (
            ("flags", patched(7, 0x0B)),
            ("cs", patched(8, 0x00)),
            ("short count", patched(9, 0x01)),
            ("BUS_BUSY", patched(6, 0x07)),
            ("DATA_NACK", patched(6, 0x11)),
            ("retired VERSION", patched(6, 0x02)),
            ("retired FRAGMENT_TIMEOUT", patched(6, 0x09)),
            ("progress beyond request", patched(6, 0x13)[:9] + b"\x03\x00"
             + bytes(REPORT - 11)),
            ("length", good[:-1]),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                check_response(request, response)

    def test_response_body_follows_rx(self):
        for name, body, valid in (
            ("spi-write-only", b"", True),
            ("spi-write-only", b"\x12", False),  # No body without RX.
            ("spi-read-only", b"\x12\x00", True),  # Zero is valid data.
            ("spi-read-only", b"\x12\x34\x56", False),  # Beyond count.
        ):
            request = bytes.fromhex(SPI_CASES[name]["output"])
            response = (request[:6] + b"\x00" + request[7:11] + body).ljust(REPORT, b"\0")
            with self.subTest(name=name, body=body.hex()):
                if valid:
                    self.assertEqual(check_response(request, response), 0x00)
                else:
                    with self.assertRaises(ValueError):
                        check_response(request, response)

class Corpus(unittest.TestCase):
    def test_names_and_references(self):
        arrays = ("feature_cases", "feature_writes", "i2c_cases", "spi_cases")
        names = [c["name"] for key in arrays for c in CORPUS[key]]
        self.assertEqual(len(names), len(set(names)))
        for key in arrays[1:]:
            for case in CORPUS[key]:
                if "info" in case:
                    self.assertEqual(FEATURES[case["info"]]["expected"], "accept")

    def test_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema is not installed")
        schema_path = Path(__file__).parents[2] / "schemas" / "ohbp-vectors.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema).validate(CORPUS)


class SpiSequencing(unittest.TestCase):
    def ready(self, name="spi1-info", report_id=0x42):
        device = FakeSpiChannel(name, report_id)
        epoch = device.parsed["epoch"]
        device.write_reset()
        self.assertEqual(device.parsed["state"], 2)
        self.assertTrue(device.run_reset())
        info = device.parsed
        self.assertEqual((info["state"], info["epoch"]), (0, epoch + 1))
        return device

    def test_clock_ceiling_selects_highest_rate_not_above(self):
        device = self.ready()
        device.write_clock(1_500_000)
        self.assertEqual(bytes(device.report), SPI_FEATURES["spi1-info-after-set"])
        device.write_clock(0xFFFF_FFFF)  # No protocol ceiling: commits max_hz.
        self.assertEqual(device.parsed["clock_hz"], 8_000_000)
        with self.assertRaisesRegex(ValueError, "min_hz"):
            device.write_clock(499_999)
        self.assertEqual(device.parsed["clock_hz"], 8_000_000)  # Unchanged.

    def test_clock_rejected_by_budget_or_state(self):
        device = self.ready("spi-info", 0x40)
        with self.assertRaisesRegex(ValueError, "min_hz"):
            device.write_clock(200_000)  # min_hz is 250 kHz.
        device.write_clock(500_000)  # Between rates: commits 250 kHz.
        self.assertEqual(device.parsed["clock_hz"], 250_000)
        device = self.ready("spi-info", 0x40)
        device.write_reset()
        with self.assertRaisesRegex(ValueError, "Idle"):
            device.write_clock(1_000_000)

    def test_bus_clear_is_not_defined_on_spi(self):
        device = self.ready()
        with self.assertRaises(ValueError):
            device.write_reset(2)
        self.assertFalse(device.resetting)

    def test_reset_aborts_and_deasserts_select(self):
        device = self.ready()
        device.receive_output(build(0x43, 5, b"\x03\x00\x00", flags=0x3F, cs=1, epoch=device.parsed["epoch"]))
        device.dispatch(hold=True)
        self.assertEqual(device.selected, 1)
        device.write_reset()
        device.receive_output(build(0x43, 6, b"\x9f", flags=0x3F, cs=1, epoch=device.parsed["epoch"]))
        device.dispatch()  # Arrives during the reset: discarded.
        self.assertTrue(device.run_reset())
        self.assertEqual((device.selected, device.deliver()), (None, None))
        self.assertEqual(len(device.bus), 1)

    def test_reset_changes_epoch_and_keeps_clock(self):
        device = self.ready()
        device.write_clock(1_500_000)
        old = build(0x43, 9, b"\x9f", flags=0x3F, cs=1, epoch=1)
        for expected in (0x00, 0x08):  # Immediate reuse is DUPLICATE.
            device.receive_output(old)
            device.dispatch()
            self.assertEqual(device.deliver()[6], expected)
        device.write_reset()
        device.run_reset()
        self.assertEqual(device.parsed["clock_hz"], 1_000_000)
        device.receive_output(old)
        device.dispatch()  # The old epoch is rejected before the ID history.
        self.assertEqual(device.deliver(), bytes.fromhex(
            "43 09 01 00 00 00 02 3f 01 00 00").ljust(REPORT, b"\0"))
        device.receive_output(build(0x43, 1, b"\x9f", flags=0x3F, cs=1, epoch=2))
        device.dispatch()  # seq restarts at 1 in the new epoch.
        self.assertEqual(device.deliver()[6], 0x00)
        self.assertEqual(len(device.bus), 2)

    def test_directions_and_fill_byte(self):
        device = self.ready()
        for flags, payload, count, tx, body in (
            (0x3F, b"\x9f\x00", 2, b"\x9f\x00", b"\xa0\xa1"),  # Full duplex.
            (0x1F, b"\x06", 1, b"\x06", b""),  # Write-only: RX discarded.
            (0x2F, b"\xff", 3, b"\xff\xff\xff", b"\xa0\xa1\xa2"),  # Read-only.
        ):
            with self.subTest(flags=flags):
                request = build(0x43, flags, payload, flags=flags, cs=1, epoch=1,
                                count=count)
                device.receive_output(request)
                device.dispatch()
                response = device.deliver()
                self.assertEqual(check_response(request, response), 0x00)
                self.assertEqual(response[11:11 + len(body) + 1], body + b"\0")
                self.assertEqual(device.bus[-1], (1, flags, tx))

    def test_failed_cleanup_leaves_channel_inhibited(self):
        device = self.ready()
        device.cleanup_ok = False
        device.write_reset()
        device.run_reset()
        self.assertEqual(device.parsed["state"], 1)
        device.receive_output(build(0x43, 11, b"\x9f", flags=0x3F, cs=1, epoch=device.parsed["epoch"]))
        device.dispatch()
        self.assertEqual((device.deliver()[6], device.selected), (0x0A, None))
        with self.assertRaises(ValueError):
            device.write_clock(1_000_000)

    def test_largest_exchange_fits_baseline(self):
        info = validate_spi_info(SPI_FEATURES["spi-info-largest-exchange"], 0x40)
        self.assertEqual(info["max_exchange"], REPORT - 11)


if __name__ == "__main__":
    unittest.main()
