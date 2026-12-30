# OpenHIDBus for Python: advanced reference

This document covers the HIDAPI backend, close and deadline behaviour for
native callers, and the obligations of custom channel implementations. The
[README](README.md) covers installation, the facades and the CLI.

## HIDAPI backend

The backend is a thin HIDAPI wrapper: it uses only HIDAPI enumeration, open,
report-descriptor, Feature and interrupt report calls, and does not read sysfs
or reset USB. It selects one interface by its OHBP Usage Page and Usage. If
multiple matches exist, select one with `--device PATH`; selection does not use
VID/PID or enumeration order.
On Linux, the backend loads the `hidapi` package's `hidraw` module when it is
available, because HIDAPI's hidraw backend reports usage fields and leaves the
kernel HID driver attached. The package's `hid` module uses libusb, which
reports zero usage fields, so it finds no candidates on Linux.
Before enabling channel Output, the backend validates a conservative
byte-field report descriptor profile against Device Identity, reads advertised
channel INFO, and reads reset status last. USB interface, speed and endpoint
properties are not visible through HIDAPI, so the backend does not check them.
The same checks and bus access apply on Linux, Windows and macOS; Windows
HIDAPI reconstructs the report descriptor, which the same profile check
validates. A request larger than one report is sent as several Output
reports: one process writes them in order through a single handle, each write
completes before the next starts, and no further report follows a failed or
uncertain write. Requests above an advertised channel limit are rejected with
the requested size and the limit before anything is sent.
If report declarations do not match Device Identity, the error identifies the
first mismatched report. Install firmware whose HID descriptor conforms to the
current protocol before retrying; INFO status alone does not establish that the
descriptor is valid.
The adapter layer exposes the INFO reads as an `AdapterStatus` snapshot;
they are not atomic. An observed change to a channel's session-fixed
capabilities or limits invalidates channel use and requires rediscovery.
Unexpected changes to readiness, clock or SPI settings invalidate cached
preparation; a later requested operation checks INFO and prepares again when
safe to do so.
Default `open_adapter()` provides read-only discovery.
`unverified_bus_io=True` enables channel access without proof of prior session
history; the caller accepts the stale traffic risks above. The CLI uses this
mode.
Any `hidapi` release from 0.15 onwards is supported; there is no version gate
or upper bound. 0.15 is the floor because it is the first release that exposes
`get_report_descriptor`, which the report-declaration check requires; an older
binding fails that check before any Output. Native HID calls run in a child process, so
they can block without holding the host interpreter's runtime lock, and a
terminal Ctrl-C interrupts the host program rather than the HID owner. If a
separate diagnostic handle is unavailable, a diagnostic that finds the main
handle busy fails as explicitly not attempted, and its reason is preserved with
the original operation error. A second call of the same kind while one is
still waiting is rejected rather than queued. Terminating
an owner on shutdown does not cancel a USB operation or prove that earlier
Output did not execute. The generic
adapter serializes access to the shared HID stream; bus wrappers read INFO
after errors and check clock/configuration results with fresh INFO.
Session close rejects new I/O and waits
for already-entered native calls before closing the HID handle, so close can
also wait indefinitely. A native caller may use
`adapter.close(native_wait_timeout=seconds)` to bound the wait for active
native I/O and a concurrent close. A requested zero wait gets one explicit
10 ms cleanup-grace turn so an already-idle backend can finish close without
turning scheduler latency into an idle-session failure. If the bounded wait
expires while waiting for active I/O,
`TimeoutError` is raised, the adapter rejects new I/O, and the handle remains
open until a later explicit `close()` after the calls finish. If another close
is in progress, timeout does not cancel it; wait for its result before reusing
the interface. Do not reopen or use the interface while old I/O remains active;
its completion may be unknown. This option does not cancel I/O. Backend close
runs after all reserved native calls return and may itself be bounded by the
caller's close wait. A context manager's automatic close has no timeout. A response observed or committed at or
after its channel's total-wait limit is reported as completion unknown. Bus
access also requires a working suspend-inclusive monotonic clock: Linux
`CLOCK_BOOTTIME`, macOS `CLOCK_MONOTONIC_RAW`, or Windows
`QueryPerformanceCounter` as identified by Python's performance counter. Access is
refused if the required clock is unavailable. Package and mock checks do not
establish native HID or bus compatibility on any platform.

If a caller is interrupted or cancelled after Output starts, the current implementation
continues waiting in that call until the response resolves or the original
total-wait limit expires. A committed result is retained on the interruption
as `request_result`; a reconciliation failure is available as
`completion_error`. If the interruption occurs before submitting the current
request, `request_not_submitted` is true. An unresolved write remains blocked, and an unattributed
provisional response is not presented as a completed result. The native call
may still complete later, but its worker stays quarantined. An interruption during reconciliation of a
failed Output retains that original failure as `write_error`.
If the deadline clock fails before any Output begins, the exception reports
`request_not_submitted` and the caller may try a new operation after the clock
is working again, unless another failure independently blocks the channel.

After an uncertain Output failure, the session stops sending fragments and
continues reading through the original limit unless the session fails first.
It preserves the write failure and any unattributed response, blocks that
channel and does not automatically retry.

For native callers, `open_adapter(total_wait_allowance_ms=...)` sets the
additional total-wait budget beyond the channel's advertised `operation_ms`.
The default is 31,000 ms; accepted values are 1,001 through 4,294,967,295 ms.
This budget includes an unmeasured USB-delivery allowance and suspended time,
and does not guarantee that a response will arrive within it. Choose a value
that accommodates the backend, other channels and expected suspend periods.
The CLI uses the default.

Linux bus access requires permission to open the selected HID interface for
read/write. This project does not ship a udev rule; configure a narrow,
administrator-managed device policy for the selected adapter rather than
making device nodes world-writable. OS permissions or exclusive opens can help
where supported, but the library does not guarantee that they prevent other HID
clients from accessing the adapter. The user must ensure exclusive access.
See the [OHBP USB session rules](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md#usb-sessions)
and [host reference](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-host.md).

## Channel implementation obligations

`I2cChannel` is an API boundary, not a USB implementation or a conformance
guarantee. A channel implementation must validate Device Identity, descriptor
and INFO reports, enforce channel state and clock,
correlate responses, preserve partial progress, and handle finite deadlines as
specified by the host reference. It must serialize operations through its
opened adapter session. It does not coordinate external HID clients or enforce
exclusive ownership of the interface; the user must prevent competing access.
It must implement `invalidate()` so all users of a failed channel observe the
failure and complete the required status and pending INFO checks before a
caller-directed operation. INFO does not establish synchronization: earlier
work or responses may remain. A clean boundary requires a new session and
exclusion of old host-buffered traffic. The caller may instead explicitly
accept the uncertainty described in the host reference. It must
implement `transfer_counted()` and `probe_read()` according to the
sentinel forms when advertising those capabilities, return validated
`I2cTransferResult` values, raise the appropriate errors, and never retry a
potentially executed operation. The CLI does not load caller-supplied modules
or factories; these interfaces are used by the library facades and test fakes.

`SpiChannel` has the same request-serialization and recovery obligations. Its
`exchange` must serialize clock preparation and exchange against other users
through the adapter session, validate any clock response and its required INFO
check before bus activity, and preserve a single chip-select interval. It
returns `SpiExchangeResult` with the accepted clock and received bytes under
the chosen history policy. It performs read-only exchanges with zero fill and
full-duplex exchanges when both directions are nonempty.

The following requirements define the integration contract for channel
implementations used by the library:

| Area | Channel implementation requirement |
| --- | --- |
| Selection and session | Validate the one OHBP interface, Device Identity, descriptor and coherent channel INFO before I/O. Reject ambiguous device selection. Serialize operations through this adapter session; external hardware coordination belongs to the caller. |
| Report/session handling | Derive report IDs from validated identity counts, normalize backend report-ID conventions, validate canonical 64-byte reports, and keep request, sequence and failure state per channel report ID. Allow only one outstanding request per channel; demultiplex the shared Input stream and correlate channel, sequence, command and target. |
| Preparation and deadlines | Track outstanding requests, enforce channel readiness, validate clock responses, and confirm required INFO. Document when stale traffic cannot be excluded; INFO and caller authorization do not prove synchronization. Transport applies the supplied finite deadline subject to backend limitations. |
| I²C operations | Preserve each submitted transfer as one bus transaction, including combined write-read boundaries. Check advertised limits and operation capabilities before submission. Only expose counted reads or read-direction probes when the implementation supports the corresponding sentinel form. |
| SPI operations | Apply the requested speed as a clock ceiling, confirm the committed clock, and preserve one select interval per exchange. Keep byte order, mode, polarity and duplex semantics exact; do not split or approximate a transfer. |
| Failure and recovery | Preserve peer status and reliable partial progress. Treat transport failure or lost/invalid response as potentially unknown completion, invalidate the affected channel, and never retry automatically. Do not implicitly reset a channel or adapter. |

Clock control and session preparation belong to the channel implementation:
the native I²C and SPI channels expose `set_clock()`, and
`SpiChannel.exchange()` applies an explicitly requested SPI clock ceiling.
`ChannelResetAuthorization` makes channel reset explicit. It requires
caller-supplied synchronized-history and board-safety evidence plus the known
clock history needed to verify post-reset state. `HidAdapter.request_system_reset`
requires explicit board-wide safety and prior-reset exclusion evidence, fences
channel Output and writes report `0x02` once. `wait_for_system_reset()` closes
the old session, waits within a caller-supplied bound (following a changed
path only when exactly one candidate is present), re-identifies the
returning adapter and performs fresh read-only discovery. A completed Feature
write confirms acceptance only; the recovery method does not report success
until the returning adapter's `Ready` status and identity fields match the
authorized reset candidate with a new session ID. Device Identity has no serial
number, so this confirms a compatible adapter, not the same physical unit; keep
other identical adapters detached during recovery. Discovery failures,
including a session change during discovery, are retried until the bound
expires. The host does not issue a USB reset; the firmware
reset itself makes the adapter re-enumerate.

If INFO observes an inhibited channel or a reset in progress, ordinary bus work
stays blocked. A synchronized, authorized reset can recover the channel and
clears that restriction only after its required INFO check passes. Reopening
with unverified history does not prove that earlier traffic is absent. A valid
`INTERNAL` or `CONTROLLER_INHIBITED` response also blocks further requests until
that caller-directed recovery succeeds.
The native SPI exchange accepts `SpiSettings` and applies complete replacement
settings when needed, verifying the response and INFO. External selection is
available only through a caller-supplied `SpiExternalSelectCoordinator`. The
coordinator receives first-edge preparation, the actual attributed outcome,
and typed exchange-abort, reset, session-change and session-close events. It
must not block the Input path or re-enter the owning session. The CLI still
requires a no-external-selects declaration.

Channel implementations can use `DeviceIdentity.from_report`, `I2cInfo.from_report`,
`SpiInfo.from_report`, `openhidbus.i2c.I2cTransfer`,
`openhidbus.spi.SpiExchange`,
and `openhidbus.codecs` for implemented protocol byte handling.
These codecs do not establish descriptor validity, a clean session, clock
state, or safe response delivery, nor reserve the adapter from external users.
A response reassembly or correlation failure must invalidate the affected
channel, and raw error statuses still require the recovery described in the
host reference.

An `I2cChannel` implementation exposes `transfer_counted()` and `probe_read()` as
part of its typed interface. It must not advertise either capability unless
it implements the corresponding protocol operation. Unsupported operations must
raise `UnsupportedOperationError` rather than emulate a different transaction.

Tests use fakes; they do not establish HID, OS, firmware, hardware, or full protocol
conformance. The focused
[transfer vectors](https://github.com/djwinter29-oss/openhidbus/tree/main/host/python/tests/vectors) exercise exact
I²C/SPI request and response bytes, including malformed correlation, status,
length and progress cases; they are vector-level codec evidence only. The
repository's historical shared corpus targets an earlier design and
is not conformance evidence for the current protocol.
