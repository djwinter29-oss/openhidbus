"""Shared validation for channel control-command responses."""

from ..errors import TransportError
from .protocol import StreamHeader


def _control_response(
    message: bytes, seq: int, command: int, success_length: int,
    statuses: frozenset[int],
) -> tuple[int, bytes]:
    header = StreamHeader.decode(message)
    if (
        header.seq != seq
        or header.cmd != command
        or header.target != 0
        or header.write_count
        or header.read_count
        or header.status not in statuses
    ):
        raise TransportError("invalid control response header")
    expected_length = 10 + success_length if header.status == 0 else 10
    if len(message) != expected_length:
        raise TransportError("invalid control response length")
    return header.status, message[10:]
