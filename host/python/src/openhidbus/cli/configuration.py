# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Strict, explicitly selected CLI board settings."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from openhidbus.ohbp._adapter import HidAdapter

_MAX_CONFIGURATION_BYTES = 64 * 1024
# The schema nests three levels; the parser's own recursion limit is
# platform-dependent, so deeper input is rejected before parsing.
_MAX_CONFIGURATION_DEPTH = 32


@dataclass(frozen=True)
class _SpiSettings:
    polarity_mask: int | None
    no_external_selects: bool


@dataclass(frozen=True)
class _Settings:
    device: str | None
    i2c: dict[int, int]
    spi: dict[int, _SpiSettings]


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate configuration key")
        result[key] = value
    return result


def _invalid_constant(value: str) -> NoReturn:
    raise ValueError(f"invalid JSON number: {value}")


def _object(value: object, allowed: set[str], name: str) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{name} must be an object")
    result: dict[str, object] = dict(value)
    if set(result) - allowed:
        raise ValueError(f"{name} contains unknown keys")
    return result


def _integer(value: object, minimum: int, maximum: int, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


def _channel(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or value != str(int(value)):
        raise ValueError("configuration channel keys must be canonical decimal numbers")
    return _integer(int(value), 0, 15, "configuration channel")


def _channel_objects(value: object, name: str) -> dict[int, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{name} must be an object")
    return {_channel(key): entry for key, entry in value.items()}


def _check_depth(text: str) -> None:
    depth = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > _MAX_CONFIGURATION_DEPTH:
                raise ValueError("configuration is nested too deeply")
        elif char in "]}":
            depth -= 1


def _read_settings(path: str) -> _Settings:
    with Path(path).open("rb") as source:
        content = source.read(_MAX_CONFIGURATION_BYTES + 1)
    if len(content) > _MAX_CONFIGURATION_BYTES:
        raise ValueError("configuration file is larger than 64 KiB")
    text = content.decode("utf-8")
    _check_depth(text)
    data: object = json.loads(
        text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant
    )
    root = _object(data, {"version", "device", "i2c", "spi"}, "configuration")
    if type(root.get("version")) is not int or root["version"] != 1:
        raise ValueError("configuration version must be 1")
    device = root.get("device")
    if device is not None and (not isinstance(device, str) or not device or "\0" in device):
        raise ValueError("configuration device must be a nonempty path")

    i2c: dict[int, int] = {}
    for channel, value in _channel_objects(root.get("i2c", {}), "i2c").items():
        entry = _object(value, {"rate_hz"}, "I2C channel")
        if "rate_hz" not in entry:
            raise ValueError("I2C channel requires rate_hz")
        i2c[channel] = _integer(entry["rate_hz"], 1, 1_000_000, "I2C rate")

    spi: dict[int, _SpiSettings] = {}
    for channel, value in _channel_objects(root.get("spi", {}), "spi").items():
        entry = _object(value, {"polarity_mask", "external_selects"}, "SPI channel")
        if not entry:
            raise ValueError("SPI channel has no settings")
        mask = (
            _integer(entry["polarity_mask"], 0, 255, "SPI polarity mask")
            if "polarity_mask" in entry
            else None
        )
        if "external_selects" in entry and entry["external_selects"] != "none":
            raise ValueError("SPI external_selects must be none")
        spi[channel] = _SpiSettings(mask, entry.get("external_selects") == "none")
    if (i2c or spi) and device is None:
        raise ValueError("board settings require a configuration device path")
    return _Settings(device, i2c, spi)


def _apply_settings(args: argparse.Namespace) -> _Settings | None:
    settings = _read_settings(args.config) if args.config is not None else None
    if settings is None:
        return None
    if args.device is not None and settings.device is not None and args.device != settings.device:
        raise ValueError("command and configuration device paths conflict")

    used_board_settings = False
    if args.family != "spidev_test":
        if args.i2c_rate_hz is None and args.channel in settings.i2c:
            args.i2c_rate_hz = settings.i2c[args.channel]
            used_board_settings = True
    else:
        spi = settings.spi.get(args.channel)
        if spi is not None:
            if spi.polarity_mask is not None:
                if (
                    args.spi_cs_polarity_mask is not None
                    and args.spi_cs_polarity_mask != spi.polarity_mask
                ):
                    raise ValueError("command and configuration SPI polarity masks conflict")
                args.spi_cs_polarity_mask = spi.polarity_mask
                used_board_settings = True
            if spi.no_external_selects:
                if args.channel not in args.no_external_selects:
                    args.no_external_selects.append(args.channel)
                used_board_settings = True
    if used_board_settings and not args.confirm_board:
        raise ValueError("saved board settings require --confirm-board")
    return settings


def _validate_settings_adapter(
    settings: _Settings | None, adapter: HidAdapter, declared: list[int]
) -> None:
    if any(channel < 0 or channel >= adapter.identity.spi_count for channel in declared):
        raise ValueError("external-select declaration references an unadvertised SPI channel")
    if settings is None:
        return
    if settings.device is not None and settings.device != adapter.selector:
        raise ValueError(
            "configuration device does not match the selected adapter; "
            "update the saved path if the adapter re-enumerated"
        )
    if any(channel >= adapter.identity.i2c_count for channel in settings.i2c):
        raise ValueError("configuration references an unadvertised I2C channel")
    if any(channel >= adapter.identity.spi_count for channel in settings.spi):
        raise ValueError("configuration references an unadvertised SPI channel")
    for channel, spi in settings.spi.items():
        if spi.polarity_mask is not None:
            info = adapter.get_spi_info(channel)
            if spi.polarity_mask >= 1 << info.capabilities.cs_count:
                raise ValueError("configuration SPI polarity mask exceeds channel select count")
