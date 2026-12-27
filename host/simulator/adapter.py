"""A small, deterministic OHBP v1 simulator; no physical bus is accessed."""

import struct
from collections import deque


class Adapter:
    """One private simulated adapter session."""

    def __init__(self) -> None:
        self.memory = bytearray(range(256))
        self.pointer = 0
        self.clock = {0x21: 100_000, 0x41: 100_000}
        self.ready = {0x21: False, 0x41: False}
        self.last = {0x21: 0, 0x41: 0}
        self.partial: dict[int, bytearray] = {}
        self.input: deque[bytes] = deque()
        self.counters = {0x21: [0] * 6, 0x41: [0] * 6}

    def feature(self, report_id: int) -> bytes:
        report = bytearray(64)
        report[0] = report_id
        if report_id == 1:
            report[1:6] = b"OHB1\x01"
            struct.pack_into("<H", report, 6, 1)
            report[8:16] = b"SIMULATR"
            report[16:24] = b"VIRTUAL "
            report[27:29] = b"\x01\x01"
        elif report_id == 0x02:
            pass
        elif report_id == 0x20:
            report[1:4] = bytes((0 if self.ready[0x21] else 3, 2, 1))
            struct.pack_into("<HHIHHHH", report, 4, 1, 64, self.clock[0x21],
                             32, 32, 0, 100)
            struct.pack_into("<HHIIIH", report, 20, *self.counters[0x21])
        elif report_id == 0x40:
            report[1:4] = bytes((0 if self.ready[0x41] else 3, 0xF1, 0))
            struct.pack_into("<HHIIIHHHH", report, 4, 1, 64, self.clock[0x41],
                             100_000, 1_000_000, 32, 32, 32, 100)
            report[28:32] = b"\x01\x00\x00\xff"
            controls, faults, transactions, tx, rx, discards = self.counters[0x41]
            struct.pack_into("<HIIIHH", report, 34, controls, transactions, tx, rx,
                             faults, discards)
        else:
            raise ValueError("unknown feature report")
        return bytes(report)

    def write(self, report: bytes) -> None:
        if len(report) != 64 or report[0] not in self.last:
            raise ValueError("invalid output report")
        report_id, flags, index, length = report[:4]
        if any(frame[0] == report_id for frame in self.input):
            self._discard(report_id)
            return
        if flags & 0xFC or not 1 <= length <= 60 or (not flags & 2 and length != 60):
            self._discard(report_id, partial=True)
            return
        if flags & 1:
            if index != 0:
                self._discard(report_id, partial=True)
                return
            self.partial[report_id] = bytearray()
        data = self.partial.get(report_id)
        if data is None or index != (len(data) // 60):
            self._discard(report_id, partial=True)
            return
        data.extend(report[4:4 + length])
        if len(data) > 64 or (len(data) == 64 and not flags & 2):
            self._discard(report_id, partial=True)
            return
        if flags & 2:
            del self.partial[report_id]
            response = self._message(report_id, bytes(data))
            if response is not None:
                for offset in range(0, len(response), 60):
                    fragment = response[offset:offset + 60]
                    frame_flags = (1 if offset == 0 else 0) | (
                        2 if offset + len(fragment) == len(response) else 0
                    )
                    frame = bytes((report_id, frame_flags, offset // 60, len(fragment)))
                    self.input.append((frame + fragment).ljust(64, b"\x00"))

    def _discard(self, report_id: int, *, partial: bool = False) -> None:
        count = 1
        if partial and self.partial.pop(report_id, None) is not None:
            count += 1
        self.counters[report_id][5] = (self.counters[report_id][5] + count) % 65536

    def _message(self, report_id: int, message: bytes) -> bytes | None:
        if len(message) < 10:
            self._discard(report_id)
            return None
        seq, cmd, reserved, write_count, read_count, target = struct.unpack_from(
            "<HBBHHH", message
        )
        if seq == 0:
            self._discard(report_id)
            return None
        if seq == self.last[report_id]:
            status, written, data = 8, 0, b""
        else:
            self.last[report_id] = seq
            known = (0x20, 0x21, 0x22) if report_id == 0x21 else (0x40, 0x41, 0x42, 0x43)
            if cmd not in known:
                status, written, data = 3, 0, b""
            elif reserved:
                status, written, data = 1, 0, b""
            elif cmd in (0x21, 0x41):
                status, written, data = self._clock(report_id, message, write_count, read_count)
            elif cmd in (0x22, 0x42):
                if len(message) != 10 or write_count or read_count:
                    status, written, data = 1, 0, b""
                else:
                    status, written, data = 0, 0, b""
            elif cmd == 0x43:
                status, written, data = self._config(message, write_count, read_count, target)
            elif cmd == 0x20:
                status, written, data = self._i2c(message, write_count, read_count, target)
            else:
                status, written, data = self._spi(message, write_count, read_count, target)
        counts = self.counters[report_id]
        transfer = cmd == (0x20 if report_id == 0x21 else 0x40)
        if transfer:
            if status == 0 or (report_id == 0x21 and status == 0x10):
                counts[2] = (counts[2] + 1) % (1 << 32)
            if 0x10 <= status <= 0x16:
                counts[1] = (counts[1] + 1) % 65536
            counts[3] = (counts[3] + written) % (1 << 32)
            counts[4] = (counts[4] + len(data)) % (1 << 32)
        elif status == 0:
            counts[0] = (counts[0] + 1) % 65536
        response_read_count = len(data) if transfer else 0
        return struct.pack("<HBBHHH", seq, cmd, status, written, response_read_count, target) + data

    def _clock(self, report_id: int, message: bytes, write: int, read: int) -> tuple[int, int, bytes]:
        if len(message) != 14 or write or read:
            return 1, 0, b""
        requested = int.from_bytes(message[10:], "little")
        if not requested or (report_id == 0x21 and requested > 1_000_000):
            return 5, 0, b""
        if report_id == 0x21 and requested != 100_000:
            return 4, 0, b""
        if report_id == 0x41 and requested < 100_000:
            return 5, 0, b""
        self.clock[report_id] = min(requested, 1_000_000)
        self.ready[report_id] = True
        return 0, 0, self.clock[report_id].to_bytes(4, "little")

    @staticmethod
    def _config(message: bytes, write: int, read: int, target: int) -> tuple[int, int, bytes]:
        if len(message) != 15 or write or read or target or message[11] & 0xFC:
            return 1, 0, b""
        if message[10] > 1 or message[14] == 0xFF:
            return 5, 0, b""
        if any(message[10:]):
            return 4, 0, b""
        return 0, 0, message[10:]

    def _i2c(self, message: bytes, write: int, read: int, target: int) -> tuple[int, int, bytes]:
        if target & 0x7C00:
            return 1, 0, b""
        if write == 0xFFFF:
            if len(message) != 10:
                return 1, 0, b""
            if read or target & 0x8000:
                return 5, 0, b""
            if not 0x08 <= target <= 0x77:
                return 5, 0, b""
            return 4, 0, b""
        if len(message) != 10 + write:
            return 1, 0, b""
        if not target & 0x8000 and not 0x08 <= target <= 0x77:
            return 5, 0, b""
        if target & 0x8000 or read == 0xFFFF or (not write and not read):
            return 4, 0, b""
        if write > 32 or read > 32:
            return 6, 0, b""
        if not self.ready[0x21]:
            return 0x0B, 0, b""
        if target != 0x50:
            return 0x10, 0, b""
        if write:
            self.pointer = message[10]
            for byte in message[11:]:
                self.memory[self.pointer] = byte
                self.pointer = (self.pointer + 1) % 256
        data = bytes(self.memory[(self.pointer + offset) % 256] for offset in range(read))
        self.pointer = (self.pointer + read) % 256
        return 0, write, data

    def _spi(self, message: bytes, write: int, read: int, target: int) -> tuple[int, int, bytes]:
        if target & 0xE000 or len(message) != 11 + write:
            return 1, 0, b""
        if target & 0xFF or not (write or read):
            return 5, 0, b""
        if target & 0x800:
            return 4, 0, b""
        half = bool(target & 0x1000)
        if write > 32 or read > 32 or (write + read if half else max(write, read)) > 32:
            return 6, 0, b""
        if not self.ready[0x41]:
            return 0x0B, 0, b""
        sent = message[11:]
        data = bytes((message[10],)) * read if half else (sent + bytes((message[10],)) * read)[:read]
        return 0, write, data
