# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Request correlation and delivery state for a session."""

from dataclasses import dataclass, field
from threading import Event

from openhidbus.adapter.runtime.api import Request as _Request
from openhidbus.errors import CompletionUnknownError
from openhidbus.ohbp.codec import ResponseReassembler, StreamHeader


@dataclass(frozen=True)
class _StreamRequest:
    """Raw command template with its sequence assigned by the active channel."""

    message: bytes
    seq: int
    requires_info: bool = False

    def encode(self) -> bytes:
        return self.seq.to_bytes(2, "little") + self.message[2:]

    def parse_response(self, message: bytes) -> bytes:
        return message


@dataclass
class _Pending:
    request: _Request
    header: StreamHeader
    response: ResponseReassembler
    previous_sequence: int
    previous_failed: bool
    previous_recovery_status: int


@dataclass
class _ExchangeWaiter:
    event: Event = field(default_factory=Event)
    result: object | None = None
    error: CompletionUnknownError | None = None
    deadline: float | None = None
    output_started: bool = False
    write_error: Exception | None = None
    end_handed_off: bool = False
    end_invoked: bool = False
    end_completed: bool = False
    input_during_write: bool = False
    provisional: bool = False
    overlapping_read: int | None = None
