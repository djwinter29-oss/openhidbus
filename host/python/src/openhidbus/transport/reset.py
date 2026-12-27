"""Validate the read-only System Reset status during discovery."""

from ..errors import OpenHidBusError, TransportError


def _validate_reset_ready(report: bytes) -> None:
    if len(report) != 64 or report[0] != 0x02:
        raise TransportError("invalid System Reset Feature report")
    if report[1] == 1 and not any(report[2:]):
        raise OpenHidBusError("adapter is rebooting; wait for it to return before using it")
    if report[1] != 0 or any(report[2:]):
        raise TransportError("invalid System Reset Feature report")
