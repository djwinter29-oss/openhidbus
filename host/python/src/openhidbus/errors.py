"""Errors exposed by the host API and its transport layer."""


class OpenHidBusError(Exception):
    """Base class for OpenHIDBus errors."""


class UnsupportedOperationError(OpenHidBusError, NotImplementedError):
    """The operation cannot be represented or is not supported."""


class SMBusBlockLengthError(OpenHidBusError):
    """A valid count-prefixed result exceeds the SMBus 32-byte block limit."""

    def __init__(self, count: int, data: bytes) -> None:
        self.count = count
        self.data = data
        super().__init__(
            f"SMBus block length {count} exceeds the 32-byte API limit"
        )


class TransportError(OpenHidBusError):
    """Communication with the adapter failed."""


class SessionMismatchError(OpenHidBusError):
    """Channel INFO belongs to a different session than Device Identity."""


class CompletionUnknownError(TransportError):
    """A submitted operation may have executed and must not be retried blindly."""


class DeviceError(OpenHidBusError):
    """A peer reported a failure, including its raw status and progress."""

    def __init__(
        self, status: int, write_count: int, read_data: bytes = b""
    ) -> None:
        self.status = status
        self.write_count = write_count
        self.read_data = read_data
        super().__init__(f"adapter returned status 0x{status:02x}")
