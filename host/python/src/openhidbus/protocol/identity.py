"""Device Identity Feature report decoding for OHBP v1."""

from dataclasses import dataclass


def _name(raw: bytes) -> str | None:
    name, separator, padding = raw.partition(b"\x00")
    if (separator and any(padding)) or any(not 0x20 <= c <= 0x7E for c in name):
        return None
    return name.decode("ascii") or None


@dataclass(frozen=True)
class DeviceIdentity:
    """Fields from one validated canonical 64-byte Device Identity report."""

    mcu_name: str | None
    board_name: str | None
    firmware_version: tuple[int, int, int] | None
    i2c_count: int
    spi_count: int
    session_id: int

    @classmethod
    def from_report(cls, report: bytes) -> "DeviceIdentity":
        if len(report) != 64 or report[0] != 0x01:
            raise ValueError("invalid Device Identity report length or ID")
        if report[1:5] != b"OHB1":
            raise ValueError("invalid Device Identity signature")
        if report[5] != 1:
            raise ValueError("unsupported OHBP version")
        session_id = int.from_bytes(report[6:8], "little")
        if not session_id:
            raise ValueError("invalid Device Identity session ID")
        i2c_count, spi_count = report[27], report[28]
        if i2c_count > 16 or spi_count > 16 or not (i2c_count or spi_count):
            raise ValueError("invalid channel counts")
        if any(report[29:]):
            raise ValueError("nonzero reserved Device Identity fields")
        version = (report[24], report[25], report[26])
        return cls(
            _name(report[16:24]),
            _name(report[8:16]),
            version if any(version) else None,
            i2c_count,
            spi_count,
            session_id,
        )

    def i2c_report_ids(self) -> tuple[tuple[int, int], ...]:
        """Return INFO and data report ID pairs, in channel order."""
        return tuple((0x20 + 2 * i, 0x21 + 2 * i) for i in range(self.i2c_count))

    def spi_report_ids(self) -> tuple[tuple[int, int], ...]:
        """Return INFO and data report ID pairs, in channel order."""
        return tuple((0x40 + 2 * i, 0x41 + 2 * i) for i in range(self.spi_count))
