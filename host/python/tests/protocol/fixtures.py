"""Reusable fixed-byte OHBP v1 report vectors for host tests."""

import json
from pathlib import Path

_VECTORS = json.loads(
    Path(__file__).parents[1]
    .joinpath("vectors", "ohbp-v1-identity-info.json")
    .read_text(encoding="utf-8")
)

IDENTITY = _VECTORS["identity"]
I2C_INFO = _VECTORS["i2c_info"]
SPI_INFO = _VECTORS["spi_info"]


def identity_report() -> bytes:
    return bytes.fromhex(IDENTITY["report"])


def i2c_info_report() -> bytes:
    return bytes.fromhex(I2C_INFO["report"])


def spi_info_report() -> bytes:
    return bytes.fromhex(SPI_INFO["report"])
