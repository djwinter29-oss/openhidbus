# Python host architecture

This document describes the current pre-alpha Python host and the remaining
design targets for its library and `ohbp` frontend. It applies the
[shared host architecture](../../docs/design/host-architecture.md) to Python. The
[protocol](../../docs/reference/openhidbus-protocol.md) owns the wire contract;
the [host reference](../../docs/reference/openhidbus-host.md) owns generic
host guidance. Neither this document nor a Python API changes those rules.
The [Python README](README.md) describes the available API and CLI in detail.

One Python distribution contains the native library and CLI, with HIDAPI as
an optional dependency. An application opens one session per adapter and
shares its channel handles. The user remains responsible for preventing
competing access by other software. No broker or cross-process exclusion is
provided. The adapter and attached peripherals are physical trust boundaries:
identity and paths select a candidate, but do not authenticate it or establish
that a transaction, clock or reset is safe.

## Implementation status and remaining gaps

These observations are not a complete conformance audit:

| Area | Current behavior | Target consequence |
| --- | --- | --- |
| Discovery | [HIDAPI discovery](src/openhidbus/backends/hidapi.py) identifies candidates. Management-only access does not validate the report layout or USB endpoints. Bus access validates a conservative report descriptor against Device Identity, channel INFO and a final reset-status check. On Linux, mapped USB interface and endpoint properties are also checked. Invalid INFO excludes that channel; a session mismatch restarts discovery with bounded attempts. | Expand backend evidence and supported descriptor representations without bypassing validation. |
| Channel state | [I²C](src/openhidbus/i2c/host_channel.py) and [SPI](src/openhidbus/spi/host_channel.py) wrappers share INFO and clock state under the channel gate. An omitted rate uses a ready channel's current clock without sending a clock command; state 3 still requires preparation. Omitted SPI settings use current validated values, and explicit settings are prepared for the operation. Probes are explicit and capability-gated. | Continue to verify ordered INFO and failure handling across handles, including native backend evidence. |
| Request lifecycle | [The dispatcher](src/openhidbus/session/channels.py) tracks END handoff and provisional responses, rejects an Input read overlapping END handoff when its order cannot be established, and starts a suspend-inclusive total-wait limit before Output. Interrupted calls continue tracking submitted work synchronously to a response or their original limit; unattributed writes remain blocked. Native calls can block beyond that limit, so the finite response-wait target is not yet met. | Isolate blocking native calls or reject incapable backends; establish backend ordering, delivery and queue-loss evidence and resolve remaining attribution and close races. |
| Lifetime | Per-handle close waits for admitted calls; session close fails unresolved waiters and waits for active native calls before closing the HID handle. A caller may bound the active-I/O wait and retry close after a timeout; native calls and the backend close itself may remain blocked. | Resolve admitted work and close races according to the shared architecture; do not imply that closing cancels physical work. |
| Physical safety and recovery | [Reset authorization](src/openhidbus/session/reset.py) refuses USB reset; channel reset and System Reset writes are not implemented. SPI requires a caller-supplied board-wide polarity mask and a no-external-selects declaration. | Complete board-wide coordination and recovery; retain uncertainty and fail closed. |
| CLI and bindings | The CLI uses literal paths, documents its default unverified history and requires explicit confirmation of saved board settings. SMBus and SpiDev expose subsets; logical routes and drop-in imports are not implemented. | Keep compatibility facades separate from the native API and make unsupported operations explicit. |
| Platform and delivery | The distribution supports Python 3.10 and later; HIDAPI is optional. CI configures Linux, Windows and macOS package checks. Deadline clocks are selected per OS. USB interface and endpoint properties are not checked on Windows, macOS or unmapped Linux paths. | Validate each OS/backend combination independently; packaging or fake tests do not establish native transport behavior. |

The current Python package is pre-alpha. Existing tests and codec vectors are
useful regression evidence, not proof that the target design or a physical
adapter is conformant. Bus I/O requires a suspend-inclusive monotonic clock
and validated HID report declarations. On Linux, mapped paths also require
valid USB interface and endpoint properties. The clock implementation selects Linux `CLOCK_BOOTTIME`, macOS
`CLOCK_MONOTONIC_RAW`, or Windows Python's performance counter when it identifies
`QueryPerformanceCounter`. Windows and macOS USB interface properties are not
checked by this backend. A management-only open can still be used for
information reads where supported. The sections below distinguish current
behavior from design requirements; an architecture requirement alone does not
establish that it has been implemented or verified.

The [shared operating policy](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
applies to Python: use validated current settings when no change is requested,
without treating ordinary differences from earlier settings as faults. Report
actual errors and preserve unknown outcomes. The CLI provides fault-specific
guidance for common bus errors and explains that Python reset operations remain
unavailable; board-specific recovery still requires a safety assessment.

## Boundaries and layout

This is the current source layout, abbreviated to its principal modules.
These responsibilities do not add to the shared wire contract:

```text
src/openhidbus/
  __init__.py          Supported native API exports
  errors.py            Public errors and preserved outcome details
  codecs.py            Shared pure Identity, message and frame codecs
  adapter/
    facade.py          Discovery/open composition and adapter information API
    information.py     Decoded, non-atomic information snapshots
  i2c/
    channel.py         Native I²C channel contract
    commands.py        Pure I²C command and response codecs
    host_channel.py    I²C preparation, commands and result interpretation
    info.py            Pure I²C INFO and capability models
    smbus.py           Optional SMBus-style mapping
    ...                I²C messages and shared input validation
  spi/
    channel.py         Native SPI channel contract
    commands.py        Pure SPI command and response codecs
    host_channel.py    SPI preparation, commands and result interpretation
    info.py            Pure SPI INFO and capability models
    spidev.py          Optional spidev-style mapping
    ...                Shared SPI input validation
  session/
    connection.py      Session lifecycle, discovery and admission
    channels.py        Channel state, gates, request tracking and ordered INFO checks
    lifetime.py        Per-handle admission and close coordination
    requests.py        Request and delivery state
    reset.py           Adapter-wide reset refusal pending safety coordination
  backends/
    descriptor.py      Conservative report declaration validation
    hidapi.py          HIDAPI integration and report normalization
    linux_reset.py     Linux-specific USB reset primitive, not enabled by the adapter
  cli/                 Parsing, selection, presentation and library composition
```

The layout is not a claim that every target capability is implemented.
Bus codecs remain in their bus packages. Third-party API compatibility is a
separate, explicitly tested target.

Dependency direction is `CLI / compatibility facade -> native adapter and bus
APIs -> session -> backend`. The adapter information component composes the
session with pure bus INFO decoders. Session and backend must not import CLI
or compatibility facades, and codecs must not access HID, clocks, threads or
application policy. The backend performs transport primitives and reports
what it can establish; it must not decide bus safety or initiate recovery.

The main data paths are:

```text
application / CLI -> adapter facade -> session -> HIDAPI -> adapter
        |                 |              ^
        +-> bus facade -> bus channel ---+
                          |
                     pure bus codecs
```

The adapter facade also composes the session with the I²C and SPI INFO
decoders. Shared codecs handle Identity, stream headers and fragmentation.
This diagram describes responsibilities, not a replaceable production
backend or an additional protocol layer.

## Native API and ownership

The native API exposes discovery, explicit open and close, validated adapter
information, I²C and SPI channel handles, and failure details for
caller-directed continuation. Recovery resets are not currently exposed. Use
Python context managers for lifetime. `open_adapter()` is management-only;
bus callers opt into `unverified_bus_io=True`. `open_i2c_channel` and
`open_spi_channel` create handles against that adapter, while `SMBus` and
`SpiDev` own the handles passed to them. See the [API guide](README.md#i²c-library)
for the supported methods and the [SPI guide](README.md#spi-library) for
board declarations. These APIs apply the
[shared logical operations](../../docs/design/host-architecture.md#logical-host-apis):

- A management-only open permits information reads, not channel Output.
  The current bus-capable open requires explicit acceptance of unverified
  history and the required backend evidence. USB reset is refused, and
  channel and System Reset writes are not implemented. A future authorized
  reset must not be equated with verified history.
- Session identity and the channel IDs are derived from validated Device
  Identity. Channel handles share the session's state and gate, but each has
  its own closed/admitted-call lifetime. Closing one handle must not close
  another or the session.
- `adapter.status`, `i2c_info` and `spi_info` expose cached validated
  snapshots. `refresh()` reads the advertised channels again; invalid INFO
  is recorded as unavailable, while a session mismatch or a change to fixed
  capabilities requires rediscovery and invalidates bus-enabled use. A
  collection of Feature reads is not atomic. The native channel `read_info`
  methods read fresh INFO without clearing pending recovery. Order INFO
  observations and state commits so an older observation cannot replace a
  later confirmed state or satisfy a post-command check.
- Successful native transfers return their documented data or result objects;
  `DeviceError` retains peer status, reliable progress and partial data on
  failure. Unknown progress is not zero. A control outcome retains both the
  command result and its required INFO check; errors may carry these details.
  Facades preserve `control_result` and `bus_operation_not_submitted` when
  wrapping preparation errors. The latter identifies the dependent transfer or
  exchange, not the control command or earlier traffic. An error after a
  successfully prepared, INFO-confirmed clock retains that result and snapshot
  as `confirmed_clock_result`, including through facades and interruptions.
  Reusing a current clock does not create such a result. An SPI exchange error
  also retains any earlier accepted, INFO-confirmed configuration from that
  exchange as `spi_configuration_result`, separate from a later control result.
  Completion unknown, local validation and peer rejection remain distinct.
- After a clock or SPI configuration returns `BUS_TIMEOUT` or `BUS_ERROR`,
  later caller-requested work requires fresh INFO confirming the prior state,
  clock and applicable SPI settings. Inhibition, unresolved delivery, unknown
  control outcomes and mismatches remain blocked; the check does not prove
  that the bus is safe or stale traffic absent.
- Do not silently split an operation, replay it, reset the adapter or claim
  rollback on timeout, interruption or close.

The `SMBus` and `SpiDev` facades map only the supported upstream-style subset
onto these native handles. They do not own transport or invent bus operations.
The SMBus subset includes single-transaction word process calls, block
writes and count-prefixed block process calls, subject to the channel's
advertised capabilities and transfer limits.
The facade's `funcs` mask conservatively reports supported SMBus-style
operations; it is derived from channel limits, not from a Linux ioctl.
The current `SpiDev` facade supports 8-bit words and only zero explicitly
requested delay, but retains channel delays that were already configured.
Its `xfer`, `xfer2` and `xfer3` currently each issue one full-duplex exchange;
this is not a claim of upstream block-select compatibility.
The [shared Python profiles](../api-profiles.md#python-compatibility-goal)
are targets, not a present drop-in compatibility claim. Package coexistence
and logical route format remain unresolved; do not publish replacement
`smbus2` or `spidev` import names until those decisions and their tests exist.

## Session, I/O and close

Enumerate without bus activity, then select exactly one candidate or an
explicit literal path. Candidate selection uses the OHBP application usage,
not VID/PID or enumeration order. On Linux, a zero usage reported for a USB
interface path can be checked against its sysfs HID descriptor. Paths can be
reused and are not board identity.

A management-only open reads Identity, reset status and channel INFO, but
does not validate the full report layout or USB endpoints and cannot issue
channel Output. `read_system_status()` returns a fresh validated snapshot
without requesting reset. A valid `Rebooting` observation invalidates channel
use on that session. For bus-enabled discovery, check mapped Linux interface and
endpoint properties where available, read the HID descriptor and Identity, compare the declared reports,
read channel INFO and check reset status last. These checks implement the
[protocol discovery requirements](../../docs/reference/openhidbus-protocol.md#discovery)
before Output. Invalid channel INFO excludes that channel; a valid session
mismatch restarts discovery, with at most three attempts under one ten-second
monotonic budget. The synchronous path checks the budget at native call
boundaries and rejects late discovery rather than publishing an expired
session. It does not interrupt a blocked call or guarantee that open returns
by the deadline. Report-layout or required backend-evidence failure prevents
Output. Do not substitute
control-endpoint Input for interrupt Input. A fresh public INFO snapshot that
changes a known ready channel to state 3 is treated as a possible session
change even if the numeric session ID matches: stop Output on the entire
interface and require rediscovery.

One session owns a single Input dispatch path and one state record per
advertised channel. A per-channel gate covers preparation, ordered INFO checks
and the dependent operation; independently tracked channels can progress while
one waits. Current callers cooperatively read under a shared read lock rather
than using a dedicated reader thread. Input dispatch does not run INFO reads or
user callbacks. Output is serialized as needed to establish fragment ordering
without holding a global state lock while awaiting a response.
Malformed Input attributable to a tracked channel fails that channel only.
Input with no identifiable advertised data report ID fails the interface.
Unsolicited Input for an advertised but untracked channel leaves that
channel unavailable in the current session because delivery is unresolved.

For each request, register the sequence and expected correlation before
Output. Release the sequence reservation only when no Output was started;
otherwise retain the sequence even if delivery is uncertain. Coordinate Input
dispatch with END handoff: reject an early response;
hold a matching response provisional until the END submission has a terminal
result; then reconcile delivery evidence under the selected history policy.
Keep unresolved writes and pending control INFO checks from being mistaken for
a safe channel. The current dispatcher starts one suspend-inclusive total-wait
limit immediately before the first Output submission and checks it before
handing off each remaining fragment. It does not implement a
separate suspend-excluding response deadline; the protocol permits using the
total limit alone when suspend cannot be detected. Distinguish that limit from
native I/O timeouts and adapter preparation time. Follow the
[sending rules](../../docs/reference/openhidbus-host.md#sending-requests),
including suspend handling. Report an unbounded native call as a limitation.

When a successful clock or SPI configuration response commits, start a
separate five-second INFO verification window. A late read cannot satisfy the
check; the command result stays known and a later caller can verify the
original expectations with a fresh read. The native Feature call is still
synchronous: the window limits which result can be accepted, not how long
the native call can block the caller.

Closing a handle stops admission through that handle and waits for admitted
calls to resolve normally or fail; other handles continue. Session close stops
new work and invalidates its handles. For each unresolved caller, expiry
wins if its deadline has elapsed when the session failure is processed;
otherwise report session failure. Both leave completion unknown. A committed
result remains known if a later INFO check or
cleanup fails. An interrupted caller does not release an outstanding request
for replacement while its session is still tracking it. Test response,
deadline, interruption and close races so each caller receives one outcome.
`HidAdapter.close(native_wait_timeout=...)` can bound the wait for active
native calls and concurrent close coordination. A timeout waiting for native
calls leaves the session closed to new work and the HID handle open for a
later explicit close; a timeout waiting for another close leaves that close
running. It does not cancel calls or bound the backend close itself. Default
and context manager close still wait without an active-I/O timeout.

## I²C and SPI preparation

Each I²C operation captures its exact intended rate under the channel gate:
use the per-operation rate first, then the handle default, then the current
validated clock. Validate capability and limits, set the rate when required, verify INFO
and issue one bus transaction. Track successful current-session clock
preparation independently of the numeric clock: state 3 still needs a clock
command and INFO confirmation even when the requested rate is unchanged. An
explicit handle rate remains the default after a per-operation override; a
handle without one follows later clock changes confirmed under the chosen
history policy.
Explicit probes and count-prefixed reads remain capability-gated; empty
transfers are not probes. Native `I2cAddress` values select seven-bit or
ten-bit mode explicitly; integer shorthand always selects seven-bit mode.
Check ten-bit support and reject ten-bit read-direction probes before clock
preparation. Failed preparation prevents the dependent transfer
and retains its outcome. The implemented standalone `set_clock` sends a
command and returns its accepted rate and verified INFO; it does not reserve
the rate for later work.

Each SPI exchange captures the complete configuration and clock ceiling.
When settings are omitted, capture the current validated channel settings
under the gate rather than changing them. An omitted native exchange speed or
`SpiDev` speed lets the channel capture the current clock under the same gate.
Current polarity that conflicts with the trusted board mask, or disabled
automatic selection, is rejected rather than silently reconfigured.
Existing delays and three-wire state are retained; a combined three-wire
exchange requires half duplex. SPI mode and bit order are exchange fields,
not persistent settings inferred from INFO.
After an accepted configuration, the required INFO check includes the
unchanged clock as well as state, session and configuration.
The session owns one trusted board-wide polarity mask for each channel; a
conflicting handle or direct configuration is rejected before Output. Board
evidence must also establish the required physical safety, including external
selects. Hold the channel gate through configuration, clock, required INFO,
exchange and external-select completion. I²C and SPI can reuse locally
confirmed clock preparation under the chosen unverified-history policy; this
is normal operation, not a gap. A matching response may be stale in that
mode, so confirmation does not prove that the current command executed or
exclude earlier traffic. For an explicit SPI ceiling, reuse is tied to the
same ceiling and the channel's current confirmed clock preparation, shared by
its handles. A later confirmed clock command replaces that association. An
omitted rate on a ready channel uses its current clock without a clock command;
state 3 still requires preparation. One exchange is one select interval; never
split it.
The implemented standalone SPI configuration and clock methods send their
commands and return accepted values and verified INFO without reserving them.

For an operation without a requested clock, the current implementation uses
the validated channel snapshot under the gate as follows:

| Observed state | Python behavior |
| --- | --- |
| Ready (0) | Use the current clock without sending a clock command solely to establish local history. |
| Clock required (3) | Send a clock command for the reported rate and check INFO before bus work, even if the numeric rate matches. |
| Inhibited (1) or resetting (2) | Do not start bus work. The session retains the recovery block when it observes either state. |
| Unresolved preparation or delivery | Do not bypass the pending check or uncertainty by reusing the reported clock. |

Explicit rates and SPI ceilings can require a clock command even on a ready
channel; successful commands have their required INFO checks. These rules
apply under the selected history policy and do not turn unverified clock
reuse into verified history. The [I²C](tests/i2c/test_host_channel.py) and
[SPI](tests/spi/test_host_channel.py) tests cover ready-state reuse, state-3
preparation and subsequent clock changes with report-level fakes.

External selection requires a coordinator implementing the
[shared coordinator contract](../../docs/design/host-architecture.md#spi-channel).
It supplies first-edge and selection assurance, receives the actual outcome and
attribution, and reports cleanup failures separately. A stale-looking accepted
response, `INTERNAL` or unknown completion does not prove clocks stopped.
Without board-specific evidence or a safe procedure, leave the channel blocked.
Callbacks must not run on the Input reader or re-enter their owning session.
Until a binding can satisfy this contract it rejects external-select exchanges.

## Recovery and backend evidence

Separate channel failures from session-wide failures. Report every affected
caller, retain known progress and required checks, and permit only
caller-directed continuation under the
[failure rules](../../docs/reference/openhidbus-host.md#handling-failures).
An INFO read, matching session ID, random initial sequence or quiet queue does
not prove that earlier traffic is absent. Unverified history can misattribute
even a successful-looking response; it is not a safe-session guarantee.

The current Python session retains a block when it observes an inhibited
channel or a reset in progress, including during discovery. A later ready INFO
does not establish the history or verify a reset. It also blocks the channel
after `INTERNAL` or `CONTROLLER_INHIBITED`, including when the response arrives
during interruption reconciliation. Channel reset and its
post-reset verification are not implemented; this conservative block lasts for
the session, including generic channel access. A new unverified session is not
proof that earlier traffic is absent.

Adapter-wide USB or System Reset requires explicit intent, an interface-wide
admission barrier and board-specific assessment of every affected SPI
channel, including unopened ones. Stop unsent Output fragments, track admitted
work and coordinate owners before reset. If safety cannot be established, do
not reset. Preserve uncertain reset outcomes and do not repeat them
automatically. Rediscover and identify the intended adapter before reuse; a new
session alone does not exclude host-buffered traffic. System Reset also has
the distinct acceptance, restart and old-traffic requirements in the
[shared architecture](../../docs/design/host-architecture.md#opening-and-ownership).

Backend capability must be backed by evidence, not guessed from an OS name.
Record report-layout and I/O conventions, ordering and queue-loss behavior,
native wait bounds, suspend behavior and reconnect handling for each claimed
OS/backend combination. If a necessary guarantee is unavailable, reject the
affected operation or use only a permitted fallback, such as the total-wait
limit when suspend intervals cannot be determined. The current backend refuses
bus access without a supported suspend-inclusive clock and validated HID
report declarations. Its total-wait allowance is 31,000 ms by
default beyond the advertised operation time, with a caller-configurable
range of 1,001 through 4,294,967,295 ms. The allowance is policy, not measured
USB-delivery evidence. HIDAPI native calls can block beyond that budget,
including while closing. Fake tests do not establish hardware behavior.

## CLI and delivery

The CLI parses and validates its options, selects a candidate and calls the
native library; it does not bypass session safety for resets or bus work.
It currently offers `device list`, `device info`, `i2cget`, `i2cset`,
`i2ctransfer`, `i2cdetect` and `spidev_test`. See the
[CLI reference and examples](README.md#cli) for supported options and
limitations.

Bus commands use unverified history without a per-command warning; help and
the CLI reference describe the stale-traffic risk. If a rate or speed is omitted,
the operation uses the current clock under the channel gate. Device INFO can
show a clock snapshot, but it may change before use. The user must ensure that
clock is safe for the attached peripherals. SPI also
requires a board-wide polarity mask and confirmation that no external selects
are present. Its mode defaults to 0 per exchange; it is not read from INFO.
The I²C clock snapshot is available through `device info` rather than printed
for every command; SPI still reports its committed exchange clock. `-y` skips
the I²C operation prompt, not saved-board confirmation. Errors, uncertain
completion and partial results remain visible.

For inhibited or internal-failure results, the CLI tells the user to stop
using the channel and explains that Python reset is unavailable. It suggests
checking shared activity for `RESOURCE_BUSY`, and inspecting the bus for
`BUS_BUSY`, `BUS_TIMEOUT` or `BUS_ERROR`; these conditions do not themselves
trigger a reset or retry. A resetting state is reported with guidance to wait
and check status, but that observation does not clear the session's recovery
block. For a possible session change or unknown completion, the CLI directs the
user to assess earlier work before continuing. These messages do not establish
that a board-specific recovery is safe.

`i2cdetect` issues explicit address probes only when the adapter advertises
the chosen direction. Probes can affect peripherals; the caller must establish
that scanning is safe. The reference firmware advertises write-direction
probing, but its implementation is hardware-unvalidated; it does not advertise
read-direction probing. Scanning preserves confirmed cells and marks unfinished
cells rather than retrying; errors and interruptions can leave the last probe's
completion unknown.

The [shared CLI contract](../cli-profile.md)
also specifies literal backend paths, per-invocation selection when multiple
candidates exist, saved-board confirmation and safe JSON path presentation.
Saved configuration does not select an adapter implicitly when multiple
candidates exist. Preserve reliable partial results and distinguish unknown
completion in diagnostics. The CLI writes requested read data or scan results
to standard output; those results can contain addresses or payloads. Normal
library logging does not log bus addresses or payloads. HID discovery may log
a backend path when a descriptor cannot be read; treat paths as potentially
sensitive.

Further work on backend evidence, session admission, bus safety coordination,
facades and CLI must keep unavailable capabilities blocked until their
requirements are met. Update the README and examples when capabilities ship.

## Packaging and platform evidence

The [package manifest](pyproject.toml) defines the `ohbp` entry point,
the `py.typed` marker and optional HID, test and quality dependencies. Pure
codecs and channel interfaces can be imported without HIDAPI. The
[distribution test](tests/test_distribution.py) builds a wheel and source
distribution, installs each outside the source tree, and checks the installed
entry point and fake-backed CLI behavior. The
[CI workflow](../../.github/workflows/python-host.yml) configures pull-request
checks for Python 3.10 and 3.14 on Linux and Windows, and Python 3.14 on macOS.
Configuration alone does not establish that a run passed or that bus I/O is
supported there.

The [2026-12-28 Python host CI run](https://github.com/djwinter29-oss/openhidbus/actions/runs/52383104756)
passed at commit `a41e488`: Linux Python 3.10–3.14 and Windows/macOS Python
3.14. It predates the HID-only admission changes and does not exercise physical
HID devices or bus traffic.

On 2026-12-28, a Linux/Pico 2 check after flashing confirmed the corrected HID
descriptor and a bus-enabled Python discovery open. It did not issue bus
Output, scan a bus, or test peripheral transactions, timing, competing clients,
suspend, recovery or other platforms. This single observation is not
conformance or interoperability evidence for those behaviors.

## Verification gates

The current [session](tests/session/), [I²C](tests/i2c/), [SPI](tests/spi/),
[backend](tests/backends/) and [CLI](tests/cli/) tests exercise fake-backed
behavior. They do not establish native USB ordering, physical bus behavior or
hardware conformance.

Before calling a part complete, add focused fake-backend tests and run the
relevant Python checks. At minimum:

- Discovery: zero, one and multiple candidates; wrong or unavailable layout;
  invalid channel INFO, session mismatch and `Rebooting`; assert no Output.
- Requests: interleaved channels; early Input; END handoff and write completion
  races; provisional responses; timeout, late Input, queue loss, interruption,
  close and session change. Verify outcomes and the absence of replay.
- Preparation: two handles with different I²C rates or SPI settings; ready
  state with an omitted rate and no extra clock command; state 3 with an equal
  reported clock; unverified-history reuse and its uncertainty; failed INFO
  checks; preservation of a successful control result and no dependent bus
  work on failure.
- Safety: conflicting board masks, unavailable external-select owner,
  unverified response attribution, cleanup failure, uncertain clocks and
  reset affecting an unopened SPI channel. Assert blocked operations and no
  unauthorized reset.
- CLI and facades: path ambiguity and escaping, unverified-history guidance,
  configured-board confirmation, unsupported operations, partial reads,
  interrupted scans and exit behavior. Compare any claimed upstream subset
  against the pinned versions in the shared architecture.

Run applicable [current-contract scenarios](../../docs/reference/openhidbus-conformance.md)
and record what was actually executed. Test real OS/backend and hardware
combinations separately, including reset and external-select fixtures; do not
infer their behavior from a fake or from another language.
