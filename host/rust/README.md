# Rust host

The [shared host operating policy](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
uses validated current settings unless a change is requested and treats
ordinary setting differences as normal. Applications should present actual
faults and safety-qualified recovery options; hosts do not automatically
retry operations or reset. The availability and limitations below still apply.

The workspace has four unpublished crates:

- `openhidbus-protocol` is a `no_std`, allocation-free OHBP codec. It
  validates Device Identity, System Reset status and I²C/SPI INFO, frames and
  reassembles messages in caller-owned storage, and encodes and validates
  I²C transfers, SPI exchanges and channel controls. Encoding a message does
  not establish that it is safe to send.
- `openhidbus-host` offers a management session over a caller-supplied
  `FeatureReader` and experimental I²C/SPI sessions over a separately supplied
  `ChannelBackend`. Snapshots are sequential, not atomic. Channel sessions
  serialize preparation and each transaction, retain peer progress and required
  INFO checks, and quarantine the stream after shared failures or uncertain
  Output delivery. Attributable Input faults quarantine only the affected
  channel if it has no in-flight Output. A quarantined channel
  cannot be handed over as clean. The experimental API still permits
  explicitly unverified sequence history, which is outside the current host
  target because even a matching response may then be stale. Its fresh-session
  path also accepts caller evidence without backend proof of a clean old-traffic
  boundary. Explicit I²C and SPI channel reset is available only with
  caller-evidenced fresh or handed-over history, without
  automatic retries. SPI exchanges support automatic select only, with a
  caller-supplied board polarity mask and an explicit assertion that no external
  selects can affect the channel. The current API serializes all channels.
  An explicitly authorized System Reset
  write is also available when the backend supports it; it does not itself
  complete recovery.
  I²C also exposes explicit read-direction probing, count-prefixed reads and
  standalone clock setting. A ready channel uses its validated current rate
  unless a different rate is requested. An expected clock-not-set state still
  requires clock preparation. `I2cOperationResult::clock` is `None` when no clock
  command was needed. SPI exposes standalone configuration and clock controls;
  omitted exchange settings use the validated current values. An explicit SPI
  ceiling reuses the clock only when a confirmed command for that ceiling still
  matches the current channel clock. Settings that conflict with the board
  polarity or require external selection are rejected.
- `openhidbus-hidapi` is a thin HIDAPI wrapper for Linux. It carries OHBP
  reports only through the platform HID API: Feature reads and writes,
  Output writes and Input reads. It does not access USB devices directly, read
  OS device trees, detach kernel drivers, clear halts or issue USB resets.
  Discovery inspects each enumerated HID descriptor and fails if
  it cannot inspect one, so permissions on unrelated HID devices can prevent
  discovery. It validates the opened report descriptor against Identity;
  alternate descriptor forms outside its bounded inspection limits are rejected.
  Malformed channel INFO is reported for that channel; a Feature transport
  error still fails the information request. `open` returns a management
  session; both it and the experimental channel backend from `open_channel`
  can send an explicitly authorized System Reset Feature report.
  `open_channel` opens the selected path three times: one handle for Feature
  reports, one read by a single worker that queues Input in the order HIDAPI
  returns it, and one used by a worker for one blocking 64-byte Output write
  at a time. Dropping the backend waits for an in-progress write to return.
  HIDAPI hides USB interface and endpoint properties, so they are not checked;
  wait allowances use the protocol's 1 ms upper bound on the polling interval.
  The HID API also does not establish that successive writes arrive in order
  and at most once, so the session rejects requests that need more than one
  Output frame before sending anything. Multi-frame responses are accepted.
  Input dropped by the OS before the reader observes it cannot be detected;
  a lost response is reported as completion unknown.
- `openhidbus-cli` builds the `ohbp` command-line front end on
  `openhidbus-hidapi`. It runs on Linux only; on other platforms it reports
  that it requires Linux and exits with status 1.

A read-direction probe can leave a target holding SDA low and block the entire
bus even if INFO reports ready. An ACK does not identify a device, and a bus
error or timeout does not prove that none is present. If later operations keep
returning `BUS_BUSY`, stop probing and follow a board-specific recovery
procedure; an adapter or USB reset is not guaranteed to free the bus. See the
[host guidance](../../docs/reference/openhidbus-host.md#i2c-sentinel-transfers).

There is **no external SPI coordinator, automatic reboot recovery, Rust CLI
bus commands or `embedded-hal` adapter**. The Linux Rust CLI currently supports
only read-only `device list` and `device info`. HIDAPI discovery remains read-only; it does not validate USB
interface or endpoint descriptors. The HIDAPI channel backend has fake-backed
ordering, handoff and failure tests but has not been tested with a physical
adapter. A supplied channel backend must meet the `ChannelBackend` ordering
and delivery contracts; the library cannot verify those claims. A backend
that does not establish ordered, at-most-once Output delivery is limited to
single-frame requests. An unverified session cannot
import inherited pending INFO checks or channel restrictions and must not
discard them. An unexpected clock-not-set response, INFO reverting to state 3
after a ready clock, or an observed reboot fences further Output on the
tracked interface. A management handle that has observed reboot cannot enable
channel I/O or issue a reset afterward, even if a later read reports Ready.
Committed peer results remain available. Discovery on an opened interface
restarts inconsistent session snapshots within one 10-second budget, and
rejects results returned after that budget. A blocking Feature call can
still delay discovery and INFO checks; Rust does not enforce independent
management or diagnostic deadlines or implement USB resume revalidation.
No physical hardware, native USB behavior, or cross-platform interoperability
has been verified. A session ID or successful
open does not exclude old traffic. Linux channel waits use the total-wait-only
policy and `CLOCK_BOOTTIME`, which includes system sleep; other targets use
`std::time::Instant` and may not count system sleep. The total-wait allowance
is currently fixed.

Channel resets require caller-evidenced verified history and a synchronized
stream; an open handle, quiet time and matching session ID do not prove either. The
caller must assess whether the reset is safe for the affected hardware; SPI
also requires an explicit safety assertion. Results retain post-reset INFO
check errors. A failed check blocks subsequent work until rechecked; an SPI
settings mismatch after an accepted reset blocks that channel for the session.
An unverified session cannot use channel reset to clear an `INTERNAL`
restriction.

The following in-process handover is an implementation-specific capability
outside the current host target, which does not transfer sequence history to
another owner. `TrackedSession::handover` consumes a
synchronized, verified session and returns an opaque single-use token with
sequence history, pending checks and restrictions. Import requires explicit
caller evidence of the same physical board and session, exclusive ownership
and exclusion of old traffic. It compares current channel clocks and SPI
settings with the handover snapshot and preserves session-long restrictions.
The library cannot establish the caller's evidence or authenticate a board.
An observed contradiction or a failed import stream check invalidates the
history; an identity mismatch can also mean the wrong board was opened. The
token is not serializable and does not support cross-process handover. The
backend's stream check cannot rule out late host-buffered traffic.

System Reset requires exclusive ownership, stopped channel Output, exclusion of
earlier reset writes and a board-specific safety assessment covering all
affected channels and external-select owners, including unopened SPI channels.
The API requires assertions about board safety and earlier reset writes; it
cannot verify them or enforce exclusive ownership. A failed pre-write check
returns the session with its restrictions intact.
Once a write is attempted, the session is consumed. A successful write proves
acceptance, not reboot completion; a failed write leaves acceptance unknown and
is never automatically retried. Preserve earlier outcomes and restrictions,
confirm reboot completion and the returning board's identity, and exclude old
traffic before resuming I/O. A session ID or path does not authenticate a board.
The adapter re-enumerates after the reboot. The library does not perform
recovery: the caller rediscovers the adapter, follows a changed OS path only
when exactly one candidate is present, and confirms matching identity fields,
a new session ID and Ready before resuming. Device Identity has no serial
number, so this confirms a compatible adapter, not the same physical unit.

The user must prevent other software, including WebHID clients, from accessing
the interface while it is in use. OS permissions or exclusive opens may help;
the library cannot control independent HID clients.

## Validation

From this directory:

```sh
cargo test --workspace
cargo clippy --workspace --all-targets -- -D warnings
cargo check -p openhidbus-protocol --target thumbv7em-none-eabihf
```

Building the HIDAPI crate on Linux needs the system `hidapi-hidraw` development
library and `pkg-config`. The last command requires that Rust target to be installed. Tests use selected
[shared current-contract vectors](../../tests/conformance/README.md) and fake readers; they
are not complete protocol conformance or hardware evidence.

For a read-only example, from this directory:

```sh
cargo run -p openhidbus-cli -- device list
cargo run -p openhidbus-cli -- device info --device /dev/hidrawN
```

Omit `--device` only when discovery finds exactly one candidate. Pass the
literal device path; discovery does not authenticate a board or reset an adapter.
Paths that cannot be represented as UTF-8 are reported as errors.

For an explicit, opt-in I²C read on Linux, use the literal HID path reported
by discovery, channel, seven-bit address, read length, nominal rate and last
sequence:

```sh
cargo run -p openhidbus-hidapi --example hid_i2c_read -- \
  /dev/hidrawN CHANNEL ADDRESS LENGTH RATE_HZ PREVIOUS_SEQ \
  --accept-unverified-history
```

Only read a target when the transaction is safe for that device. A matching
response may be stale; a path or a successful open does not prove otherwise.
The example prints requested read bytes and peer status. It never resets or
retries the operation.

## Remaining work

Validate the HIDAPI channel backend and its ordering, loss, lifecycle and
suspend behavior against the [host reference](../../docs/reference/openhidbus-host.md)
and real hardware; fragmented Output stays rejected until ordering evidence
exists. Complete tracked channel concurrency, history, recovery, and the
remaining native I²C/SPI operations. Preserve
transaction boundaries, partial progress and unknown completion; never retry
or reset implicitly. Optional `embedded-hal` support is subject to the
[profile's limitations](../api-profiles.md#spi-api).
Python remains the reference CLI; the Rust frontend is an incomplete subset.
