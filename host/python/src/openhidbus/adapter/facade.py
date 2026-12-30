# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Full device adapter composed from transport, I²C, and SPI."""

from math import isfinite
from threading import Lock
from time import monotonic, sleep
from typing import Any

from openhidbus.adapter.information import AdapterInformation
from openhidbus.adapter.information import AdapterStatus as AdapterStatus
from openhidbus.codecs import SystemStatus
from openhidbus.errors import (
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.i2c import I2cInfo
from openhidbus.session.channels import DEFAULT_TOTAL_WAIT_ALLOWANCE_MS, HidChannel
from openhidbus.session.connection import (
    HidSession,
    _new_discovery_deadline,
    discover_selectors,
    open_session,
)
from openhidbus.session.reset import SystemResetAuthorization, SystemResetOutcome
from openhidbus.spi import SpiInfo


class HidAdapter:
    """Full adapter facade over a raw HID session."""

    def __init__(self, session: HidSession) -> None:
        self._session = session
        self.identity = session.identity
        self._information = AdapterInformation(session)
        status = self._information.status
        eligible = frozenset(
            [0x21 + 2 * channel for channel in status.i2c_infos]
            + [0x41 + 2 * channel for channel in status.spi_infos]
        )
        unresolved_resets = frozenset(
            [
                0x21 + 2 * channel
                for channel, info in status.i2c_infos.items()
                if info.state in (1, 2)
            ]
            + [
                0x41 + 2 * channel
                for channel, info in status.spi_infos.items()
                if info.state in (1, 2)
            ]
        )
        session._complete_discovery(eligible, unresolved_resets)

    @property
    def selector(self) -> str:
        return self._session.selector

    @property
    def status(self) -> AdapterStatus:
        return self._information.status

    def __enter__(self) -> "HidAdapter":
        if self._session.closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)

    def i2c_info(self, channel: int) -> I2cInfo:
        return self._information.i2c_info(channel)

    def spi_info(self, channel: int) -> SpiInfo:
        return self._information.spi_info(channel)

    def read_system_status(self) -> SystemStatus:
        """Read the adapter's current System Reset status without writing."""
        return self._information.read_system_status()

    def request_system_reset(self, authorization: SystemResetAuthorization) -> SystemResetOutcome:
        """Submit one authorized reboot and keep Output fenced."""
        return self._session.request_system_reset(authorization)

    def wait_for_system_reset(
        self, outcome: SystemResetOutcome, timeout: float = 5.0
    ) -> "HidAdapter":
        """Wait for a known accepted reset and return a re-identified adapter."""
        if (
            not isinstance(timeout, (int, float))
            or isinstance(timeout, bool)
            or timeout <= 0
            or not isfinite(timeout)
        ):
            raise ValueError("System Reset recovery timeout must be positive")
        if outcome.accepted is not True:
            raise UnsupportedOperationError(
                "System Reset acceptance is unknown; restart cannot be confirmed"
            )
        if outcome.selector is None or outcome.prior_identity is None:
            raise UnsupportedOperationError(
                "System Reset recovery lacks adapter re-identification evidence"
            )
        deadline = monotonic() + timeout
        self.close(native_wait_timeout=max(0.0, deadline - monotonic()))
        prior = outcome.prior_identity
        last_error: BaseException | None = None
        while monotonic() < deadline:
            # Re-enumeration can assign a new OS path, so fall back to the only
            # remaining candidate; several candidates cannot be told apart.
            try:
                selectors = discover_adapters()
                if outcome.selector in selectors:
                    selector = outcome.selector
                elif len(selectors) == 1:
                    selector = selectors[0]
                elif selectors:
                    raise TransportError(
                        "several adapters are present; the returning adapter cannot be identified"
                    )
                else:
                    raise TransportError("the adapter has not returned")
                adapter = open_adapter(selector)
            except (
                OSError,
                TransportError,
                SessionMismatchError,
                ValueError,
                UnsupportedOperationError,
            ) as exc:
                last_error = exc
                sleep(min(0.05, max(0.0, deadline - monotonic())))
                continue
            current = adapter.identity
            same_adapter = (
                current.board_name == prior.board_name
                and current.mcu_name == prior.mcu_name
                and current.firmware_version == prior.firmware_version
                and current.i2c_count == prior.i2c_count
                and current.spi_count == prior.spi_count
                and current.session_id != prior.session_id
            )
            if same_adapter:
                return adapter
            adapter.close()
            last_error = TransportError(
                "the returning adapter reported the prior session ID"
                if current.session_id == prior.session_id
                else "the returning adapter does not match the reset candidate"
            )
            sleep(min(0.05, max(0.0, deadline - monotonic())))
        error = TransportError("System Reset restart was not confirmed in time")
        if last_error is not None:
            error.__cause__ = last_error
        raise error

    def refresh(self) -> AdapterStatus:
        """Read every advertised channel INFO into a facade view."""
        return self._information.refresh()

    def feature_report(self, report_id: int) -> bytes:
        return self._information.feature_report(report_id)

    def diagnostic_feature_report(self, report_id: int) -> bytes:
        return self._session.diagnostic_feature_report(report_id)

    def _channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel:
        return self._session.channel(report_id, max_message_size, operation_ms)

    def close(self, *, native_wait_timeout: float | None = None) -> None:
        """Close the adapter, optionally bounding native I/O and close coordination waits."""
        if native_wait_timeout is None:
            self._session.close()
        else:
            self._session.close(native_wait_timeout=native_wait_timeout)


_shared_lock = Lock()
_shared: dict[str, list[Any]] = {}


def _facade_adapter(adapter: "HidAdapter | str | None") -> tuple[HidAdapter, bool]:
    """Return the adapter for a compatibility facade and whether it is shared.

    Without a selector, the only adapter on the system is used. Facades that
    name the same adapter share one session; release it with
    ``_release_facade_adapter``.
    """
    if isinstance(adapter, HidAdapter):
        return adapter, False
    if adapter is not None and not isinstance(adapter, str):
        raise ValueError("adapter must be a selector or an open adapter")
    with _shared_lock:
        key = adapter
        if key is None:
            selectors = discover_selectors()
            key = selectors[0] if len(selectors) == 1 else None
        entry = _shared.get(key) if key is not None else None
        if entry is not None and not entry[0]._session.closed:
            entry[1] += 1
            return entry[0], True
        opened = open_adapter(key, unverified_bus_io=True)
        _shared[opened.selector] = [opened, 1]
        return opened, True


def _release_facade_adapter(adapter: HidAdapter) -> None:
    """Close a shared facade adapter when its last facade releases it."""
    with _shared_lock:
        entry = _shared.get(adapter.selector)
        if entry is not None and entry[0] is adapter:
            entry[1] -= 1
            if entry[1]:
                return
            del _shared[adapter.selector]
    adapter.close()


def discover_adapters() -> tuple[str, ...]:
    """List candidate adapter selectors without opening interfaces."""
    return discover_selectors()


def open_adapter(
    selector: str | None = None,
    *,
    unverified_bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> HidAdapter:
    """Open read-only or accept unverified bus I/O.

    Unverified bus I/O can encounter old requests or responses. The host does
    not reset USB itself; a firmware System Reset re-enumerates the adapter.
    The total-wait allowance is added to each channel's advertised operation
    time.
    """
    deadline = _new_discovery_deadline()
    for attempt in range(3):
        session = open_session(
            selector,
            unverified_bus_io=unverified_bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            _discovery_deadline=deadline,
        )
        try:
            return HidAdapter(session)
        except SessionMismatchError as exc:
            _cleanup_preserving_error(session.close, exc)
            if attempt == 2 or exc.cleanup_errors:
                raise
            selector = session.selector
        except BaseException as exc:
            _cleanup_preserving_error(session.close, exc)
            raise
    raise AssertionError("unreachable discovery retry")
