# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Packet-level model of OHBP report framing. Not evidence about a USB stack."""

import unittest

PACKET = 64
I2C0, I2C1, SPI0 = 0x21, 0x23, 0x41
MIXED = {I2C0: 63, I2C1: 271, SPI0: 1023}
UNIFORM = {I2C0: 64, I2C1: 64}


def valid_name(field: bytes) -> bool:
    text = field.split(b"\0", 1)
    name = text[0]
    return all(0x20 <= b <= 0x7e for b in name) and (
        len(text) == 1 or all(b == 0 for b in text[1]))


def sizes_valid(sizes: dict[int, int]) -> bool:
    """Descriptor check of the channel-size invariant for one interface."""
    if any(not (14 if rid < 0x40 else 12) <= r <= 1023
           for rid, r in sizes.items()):
        return False
    return max(sizes.values()) <= PACKET or all(r % PACKET for r in sizes.values())


def packets(data: bytes) -> list[bytes]:
    return [data[i:i + PACKET] for i in range(0, len(data), PACKET)]


def request(rid: int, size: int, seq: int = 1, payload: bytes = b"") -> bytes:
    """A report with an epoch of zero; only framing and ``seq`` matter here."""
    return (bytes([rid, seq, 0, 0, 0, 0, 0x20]) + payload).ljust(size, b"\0")


class Device:
    """Output framing plus acceptance step 1; accepted reports are recorded."""

    def __init__(self, sizes: dict[int, int]):
        self.sizes, self.longest = sizes, max(sizes.values())
        self.assembly, self.reset_seen = b"", False
        self.accepted: list[bytes] = []

    def packet(self, data: bytes) -> None:
        self.assembly += data
        if len(data) == PACKET and self.longest > PACKET:
            return
        transfer, reset_seen = self.assembly, self.reset_seen
        self.assembly, self.reset_seen = b"", False
        size = self.sizes.get(transfer[0]) if transfer else None
        valid_length = ((self.longest <= PACKET and len(transfer) == size)
                        or (self.longest > PACKET
                            and len(transfer) in (size, self.longest)))
        if (size is None or not valid_length or any(transfer[size:])):
            return
        if transfer[1] and not reset_seen:
            self.accepted.append(transfer[:size])

    def send(self, data: bytes) -> None:
        for part in packets(data):
            self.packet(part)

    def reset(self, rid: int) -> None:
        if self.assembly[:1] == bytes([rid]):
            self.reset_seen = True

    def clear_halt(self) -> None:
        self.assembly, self.reset_seen = b"", False


class SizeRule(unittest.TestCase):
    def test_sizes(self):
        for sizes, valid in (
            (UNIFORM, True), (MIXED, True), ({I2C0: 14, SPI0: 12}, True),
            ({I2C0: 64, I2C1: 271}, False), ({I2C0: 320}, False),
            ({SPI0: 1024}, False), ({I2C0: 13}, False), ({SPI0: 11}, False),
        ):
            with self.subTest(sizes=sizes):
                self.assertEqual(sizes_valid(sizes), valid)

    def test_every_permitted_report_ends_in_a_short_packet(self):
        for size in range(12, 1024):
            if size % PACKET:
                self.assertLess(len(packets(bytes(size))[-1]), PACKET)

    def test_device_identity_names(self):
        self.assertTrue(valid_name(b"Pico\0\0\0"))
        self.assertTrue(valid_name(b"Pico"))
        self.assertFalse(valid_name(b"Pico\0X\0"))
        self.assertFalse(valid_name(b"Pi\xe2"))


class Output(unittest.TestCase):
    def test_reports_of_every_size_are_accepted(self):
        for sizes in (UNIFORM, MIXED):
            device = Device(sizes)
            sent = [request(rid, size, payload=b"\xa5" * 6)
                    for rid, size in sizes.items()]
            for report in sent:
                device.send(report)
            self.assertEqual(device.accepted, sent)

    def test_zero_bytes_up_to_longest_report_are_ignored(self):
        device = Device(MIXED)
        sent = [request(rid, size) for rid, size in MIXED.items()]
        for report in sent:
            device.send(report.ljust(1023, b"\0"))
        self.assertEqual(device.accepted, sent)

    def test_intermediate_padding_is_rejected(self):
        device = Device(MIXED)
        device.send(request(I2C0, 63).ljust(64, b"\0"))
        device.packet(b"\0")
        device.send(request(I2C1, 271).ljust(320, b"\0"))
        device.packet(b"\0")
        self.assertEqual(device.accepted, [])

    def test_discards_leave_the_next_report_intact(self):
        good = request(I2C0, 63)
        long = request(I2C1, 271)
        for name, bad in {
            "unknown ID": request(0x25, 271),
            "report ID zero": bytes(63),
            "short": long[:200],
            "nonzero byte after report": long + b"\0" * 20 + b"\1",
            "longer than the longest": request(SPI0, 1023) + b"\0" * 2,
        }.items():
            with self.subTest(name):
                device = Device(MIXED)
                device.send(bad)
                device.send(good)
                self.assertEqual(device.accepted, [good])

    def test_empty_packet(self):
        device = Device(MIXED)
        device.packet(b"")
        device.send(request(I2C1, 271)[:128])
        device.packet(b"")
        device.send(request(I2C0, 63))
        self.assertEqual(device.accepted, [request(I2C0, 63)])


class AbandonedOutput(unittest.TestCase):
    def setUp(self):
        self.device = Device(MIXED)
        self.write = request(I2C1, 271, payload=b"\xee" * 264)
        self.next = request(I2C0, 63, seq=7)

    def test_unrecovered_bytes_cannot_form_a_valid_mixed_size_report(self):
        self.device.send(self.write[:256])
        self.device.send(self.next)
        self.assertEqual(self.device.accepted, [])

    def test_reset_and_flush_recover_for_every_abandoned_length(self):
        for rid, size in ((I2C1, 271), (SPI0, 1023)):
            for sent in range(0, size, PACKET):
                for flush in MIXED:
                    with self.subTest(rid=rid, sent=sent, flush=flush):
                        device = Device(MIXED)
                        device.send(request(rid, size, payload=b"\xee" * (size - 7))[:sent])
                        device.reset(rid)
                        device.send(request(flush, MIXED[flush], seq=0))
                        device.send(self.next)
                        self.assertEqual(device.accepted, [self.next])

    def test_reset_without_flush_loses_the_next_request(self):
        self.device.send(self.write[:256])
        self.device.reset(I2C1)
        self.device.send(self.next)
        self.assertEqual(self.device.accepted, [])

    def test_clearing_a_halt_drops_the_unfinished_transfer(self):
        self.device.send(self.write[:256])
        self.device.clear_halt()
        self.device.send(self.next)
        self.assertEqual(self.device.accepted, [self.next])

    def test_reset_fifo_packets_cannot_publish_idle_before_drain(self):
        # Packets already ACKed by the SIE remain in OUT FIFO during reset.
        # The reset snapshot first marks and drains 256 bytes, then a flush
        # ends a new transfer. No stale packet is evaluated after Idle.
        self.device.reset(I2C1)
        self.device.packet(self.write[:64])
        self.device.packet(self.write[64:128])
        self.device.packet(self.write[128:192])
        self.device.packet(self.write[192:256])
        self.device.packet(bytes([I2C0]) + bytes(62))
        self.device.send(self.next)
        self.assertEqual(self.device.accepted, [self.next])


if __name__ == "__main__":
    unittest.main()
