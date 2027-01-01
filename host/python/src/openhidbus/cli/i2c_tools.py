# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Parse and run the supported i2c-tools-style operations."""

import argparse
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from openhidbus.errors import DeviceError, _evidence
from openhidbus.i2c import I2cMessage, SMBus
from openhidbus.ohbp.i2c_commands import I2cTransferResult


@dataclass(frozen=True)
class _Request:
    command: str
    address: int = 0
    register: int | None = None
    mode: str = ""
    values: tuple[int, ...] = ()
    length: int = 0
    messages: tuple[I2cMessage, ...] = ()


@dataclass
class _ScanState:
    start_address: int
    end_address: int
    probe_mode: Literal["write", "read"]
    checked: set[int] = field(default_factory=set)
    found: set[int] = field(default_factory=set)
    complete: bool = False


def _bounded(value: int, minimum: int, maximum: int, name: str) -> int:
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _integer(value: str, name: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise ValueError(f"invalid {name}") from exc


def _prepare_get(args: argparse.Namespace) -> _Request:
    address = _bounded(args.address, 0x08, 0x77, "address")
    if args.register is None:
        if args.mode != "b" or args.length is not None:
            raise ValueError("a mode or length requires a register")
        return _Request("get", address=address)
    register = _bounded(args.register, 0, 0xFF, "register")
    if args.mode not in ("b", "w", "i"):
        raise ValueError("unsupported i2cget mode; use b, w or i")
    if args.mode != "i" and args.length is not None:
        raise ValueError("length is only supported for i2cget mode i")
    length = (
        _bounded(args.length if args.length is not None else 32, 1, 32, "length")
        if args.mode == "i"
        else 0
    )
    return _Request("get", address, register, args.mode, length=length)


def _prepare_set(args: argparse.Namespace) -> _Request:
    address = _bounded(args.address, 0x08, 0x77, "address")
    register = _bounded(args.register, 0, 0xFF, "register")
    tokens = list(args.values)
    mode = tokens.pop() if tokens and tokens[-1] in ("b", "w", "i", "c") else ""
    mode = mode or ("b" if tokens else "c")
    if mode == "c":
        if tokens:
            raise ValueError("short write does not accept a value")
    elif mode in ("b", "w"):
        if len(tokens) != 1:
            raise ValueError(f"i2cset mode {mode} requires one value")
    elif not 1 <= len(tokens) <= 32:
        raise ValueError("i2cset mode i requires 1 to 32 values")
    maximum = 0xFFFF if mode == "w" else 0xFF
    values = tuple(_bounded(_integer(token, "value"), 0, maximum, "value") for token in tokens)
    return _Request("set", address, register, mode, values)


def _prepare_transfer(args: argparse.Namespace) -> _Request:
    tokens = args.descriptors
    messages: list[I2cMessage] = []
    kinds: list[str] = []
    address: int | None = None
    first_address: int | None = None
    index = 0
    while index < len(tokens):
        match = re.fullmatch(r"([rw])([0-9]+)(?:@(.+))?", tokens[index])
        if match is None:
            raise ValueError("expected descriptor rLENGTH[@ADDRESS] or wLENGTH[@ADDRESS]")
        kind, length_text, target = match.groups()
        length = int(length_text)
        if length < 1:
            raise ValueError("message length must be at least 1")
        if target is not None:
            address = _bounded(_integer(target, "address"), 0x08, 0x77, "address")
        if address is None:
            raise ValueError("the first descriptor requires an address")
        if first_address is None:
            first_address = address
        if address != first_address:
            raise ValueError("messages to different addresses are not supported")
        index += 1
        if kind == "w":
            if len(tokens) - index < length:
                raise ValueError("not enough write data for descriptor")
            data = [
                _bounded(_integer(token, "write byte"), 0, 0xFF, "write byte")
                for token in tokens[index : index + length]
            ]
            index += length
            messages.append(I2cMessage.write(address, data))
        else:
            messages.append(I2cMessage.read(address, length))
        kinds.append(kind)
        if len(messages) > 2:
            raise ValueError("only one message or one write-read pair is supported")
    if len(messages) == 2 and kinds != ["w", "r"]:
        raise ValueError("only a write followed by a read is supported")
    return _Request("transfer", messages=tuple(messages), mode="".join(kinds))


def _prepare(args: argparse.Namespace) -> _Request:
    if args.family == "i2cget":
        return _prepare_get(args)
    if args.family == "i2cset":
        return _prepare_set(args)
    return _prepare_transfer(args)


def _execute(request: _Request, bus: SMBus) -> str | None:
    if request.command == "transfer":
        bus.i2c_rdwr(*request.messages)
        if request.mode.endswith("r"):
            return " ".join(f"0x{value:02x}" for value in request.messages[-1])
        return None
    address = request.address
    register = request.register
    if request.command == "get":
        if register is None:
            return f"0x{bus.read_byte(address):02x}"
        if request.mode == "b":
            return f"0x{bus.read_byte_data(address, register):02x}"
        if request.mode == "w":
            return f"0x{bus.read_word_data(address, register):04x}"
        return " ".join(
            f"0x{value:02x}" for value in bus.read_i2c_block_data(address, register, request.length)
        )
    if register is None:
        raise ValueError("i2cset requires a register")
    if request.mode == "c":
        bus.write_byte(address, register)
    elif request.mode == "b":
        bus.write_byte_data(address, register, request.values[0])
    elif request.mode == "w":
        bus.write_word_data(address, register, request.values[0])
    else:
        bus.write_i2c_block_data(address, register, request.values)
    return None


def _scan_addresses(bus: SMBus, state: _ScanState, on_result: Callable[[int], None]) -> None:
    probe = bus.write_quick if state.probe_mode == "write" else bus.read_quick
    for address in range(state.start_address, state.end_address + 1):
        try:
            probe(address)
        except DeviceError as exc:
            if exc.status != 0x10:
                raise
        except KeyboardInterrupt as exc:
            result = _evidence(exc, "request_result")
            if isinstance(result, I2cTransferResult) and result.status in (0, 0x10):
                if result.status == 0:
                    state.found.add(address)
                state.checked.add(address)
                on_result(address)
            raise
        else:
            state.found.add(address)
        state.checked.add(address)
        on_result(address)
