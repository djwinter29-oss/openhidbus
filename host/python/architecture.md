# Python host architecture

This is the proposed redesign of the Python host library and `ohbp` frontend,
not a description of completed implementation or conformance. It applies the
[shared host architecture](../../docs/host/architecture.md) to Python. The
[protocol](../../docs/reference/openhidbus-protocol.md) owns the wire contract;
the [host reference](../../docs/reference/openhidbus-host.md) owns generic
host guidance. Neither this document nor a Python API changes those rules.
The [Python README](README.md) describes the currently available project.

The target is one Python distribution containing a native library and CLI.
An application opens one session per adapter and shares its channel handles.
The user remains responsible for preventing competing access by other
software. No broker or cross-process exclusion is implied.

## Current gaps driving the redesign

These are observations of the current code, not a complete conformance audit:

| Area | Current behavior | Target consequence |
| --- | --- | --- |
| Discovery | [HIDAPI discovery](src/openhidbus/backends/hidapi.py) identifies candidates; Linux bus access checks sysfs interface and endpoint properties, a conservative descriptor profile and INFO before the final reset-status check. Other backend and hardware evidence is incomplete. | Validate all required discovery evidence before Output and fail closed when it is unavailable. |
| Channel state | [I²C](src/openhidbus/i2c/host_channel.py) and [SPI](src/openhidbus/spi/host_channel.py) wrappers share INFO and clock history under the channel gate. I²C handles capture a rate and require explicit probes. Native SPI exchanges can capture duplex, fill and supported channel settings. | Verify ordered INFO and complete settings and failure handling across handles. |
| Request lifecycle | [The dispatcher](src/openhidbus/session/channels.py) tracks END handoff and provisional responses, rejects an Input read overlapping END handoff when its order cannot be established, and starts its wait before Output. Interrupted calls continue tracking submitted work synchronously to a response or their original deadline; unattributed writes remain blocked. Other delivery races still require work. | Establish delivery and response attribution under the prescribed deadlines and races. |
| Lifetime | Per-handle close waits for admitted calls; session close fails unresolved waiters and waits for active native calls before closing the HID handle. Native calls may remain blocked; not all close races are covered. | Resolve admitted work and close races according to the shared architecture; do not imply that closing cancels physical work. |
| Physical safety and recovery | [Reset authorization](src/openhidbus/session/reset.py) refuses reset until all SPI select owners can be assessed. SPI requires a caller-supplied board-wide polarity mask and a no-external-selects declaration. | Complete board-wide coordination and recovery; retain uncertainty and fail closed. |
| CLI and bindings | The CLI uses literal paths, explicit unverified history and explicitly confirmed saved board settings; logical routes are not implemented. | Keep compatibility facades separate from the native API and make unsupported operations explicit. |

The current Python package is pre-alpha. Existing tests and codec vectors are
useful regression evidence, not proof that the target design or a physical
adapter is conformant.

## Target boundaries and layout

These are Python implementation responsibilities, not additions to the shared
wire contract. Retain the existing layer names where they already fit:

```text
src/openhidbus/
  __init__.py          Supported native API exports
  errors.py            Public errors and preserved outcome details
  codecs.py            Shared pure Identity, message and frame codecs
  adapter/
    facade.py          Discovery/open composition and adapter information API
    information.py     Decoded, non-atomic information snapshots
  i2c/
    channel.py         Native I²C handle and channel contract
    commands.py        Pure I²C command and response codecs
    host_channel.py    I²C preparation, commands and result interpretation
    info.py            Pure I²C INFO and capability models
    smbus.py           Optional SMBus-style mapping
    ...                I²C messages and shared input validation
  spi/
    channel.py         Native SPI handle and channel contract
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
    reset.py           Explicit adapter-wide reset coordination
  backends/
    descriptor.py      Conservative report declaration validation
    hidapi.py          HIDAPI integration and report normalization
    linux_reset.py     Linux-specific USB reset primitive, if available
  cli/                 Parsing, selection, presentation and library composition
```

The tree is a target, not a claim that every file exists. Split a module only
when its responsibility warrants it; bus codecs may remain in their bus
packages. Remove obsolete forwarding modules as part of the refactor rather
than maintaining old OpenHIDBus import paths. Update project imports, tests,
examples and packaging together. Third-party API compatibility remains a
separate, explicitly tested target.

Dependency direction is `CLI / compatibility facade -> native adapter and bus
APIs -> session -> backend`. The adapter information component composes the
session with pure bus INFO decoders. Session and backend must not import CLI
or compatibility facades, and codecs must not access HID, clocks, threads or
application policy. The backend performs transport primitives and reports
what it can establish; it must not decide bus safety or initiate recovery.

## Native API and ownership

The native API exposes discovery, explicit open and close, validated adapter
information, I²C and SPI channel handles, and caller-directed recovery. Use
Python context managers for lifetime. Exact method signatures are an
implementation detail, but they must support the
[shared logical operations](../../docs/host/architecture.md#logical-host-apis):

- A management-only open permits information reads and explicitly authorized
  reset, not channel Output. A bus-capable open needs a history decision and
  the required backend evidence. Do not equate opening or resetting with
  verified history.
- Session identity and the channel IDs are derived from validated Device
  Identity. Channel handles share the session's state and gate, but each has
  its own closed/admitted-call lifetime. Closing one handle must not close
  another or the session.
- Information reads return validated snapshots with individual failures
  surfaced. A collection of Feature reads is not an atomic adapter snapshot.
  Order per-channel INFO reads and state commits so an older observation cannot
  replace a later confirmed state or satisfy a post-command check. The native
  I²C and SPI channel `read_info` methods return snapshots without clearing
  pending recovery.
- Native bus results preserve peer status, reliable write/read progress and
  data. Unknown progress is not zero. A control outcome retains both the
  command result and its required INFO check; errors may carry these details.
  Completion unknown, local validation and peer rejection remain distinct.
- Do not silently split an operation, replay it, reset the adapter or claim
  rollback on timeout, interruption or close.

The `SMBus` and `SpiDev` facades map only the supported upstream-style subset
onto these native handles. They do not own transport or invent bus operations.
The [shared Python profiles](../../docs/host/architecture.md#python-compatibility-goal)
are targets, not a present drop-in compatibility claim. Package coexistence
and logical route format remain unresolved; do not publish replacement
`smbus2` or `spidev` import names until those decisions and their tests exist.

## Session, I/O and close

On open, enumerate without bus activity, select exactly one candidate or the
explicit path, revalidate it, and perform discovery in the
[protocol-defined order](../../docs/reference/openhidbus-protocol.md#discovery).
Invalid channel INFO excludes that channel; a valid session mismatch restarts
bounded discovery. A missing mandatory report-layout check prevents Output.
OS-visible interface and endpoint properties are checked as required by the
host reference. Do not substitute control-endpoint Input for interrupt Input.

One session owns a single Input dispatch path and one state record per
advertised channel. A per-channel gate covers preparation, ordered INFO checks
and the dependent operation; independently tracked channels can progress while
one waits. The reader does not run INFO reads or user callbacks. Serialize
Output as needed to establish fragment ordering without holding a global
state lock while awaiting a response.

For each request, register the sequence and expected correlation before
Output. Coordinate Input dispatch with END handoff: reject an early response;
hold a matching response provisional until the END submission has a terminal
result; then reconcile delivery evidence under the selected history policy.
Keep unresolved writes and pending control INFO checks from being mistaken for
a safe channel. Start the response and total-wait budgets immediately before
the first Output submission; distinguish them from native I/O timeouts and
adapter preparation time. Follow the
[sending rules](../../docs/reference/openhidbus-host.md#sending-requests),
including suspend handling. Report an unbounded native call as a limitation.

Closing a handle stops admission through that handle and waits for admitted
calls to resolve normally or fail; other handles continue. Session close stops
new work, invalidates its handles and gives each unresolved caller an unknown
completion outcome. A committed result remains known if a later INFO check or
cleanup fails. An interrupted caller does not release an outstanding request
for replacement while its session is still tracking it. Test response,
deadline, interruption and close races so each caller receives one outcome.

## I²C and SPI preparation

Each I²C operation captures its exact intended rate. Under the shared channel
gate, validate capability and limits, set the rate when required, verify INFO
and issue one bus transaction. Track successful current-session clock
preparation independently of the numeric clock. Explicit probes and
count-prefixed reads remain capability-gated; empty transfers are not probes.
Failed preparation prevents the dependent transfer and retains its outcome.
The implemented standalone `set_clock` sends a command and returns its
accepted rate and verified INFO; it does not reserve the rate for later work.

Each SPI exchange captures the complete configuration and clock ceiling.
The session owns one trusted board-wide polarity mask for each channel; a
conflicting handle or direct configuration is rejected before Output. Board
evidence must also establish the required physical safety, including external
selects. Hold the channel gate through configuration, clock, required INFO,
exchange and external-select completion. Reuse a confirmed clock only for the
same requested ceiling with trusted current-session history. One exchange is
one select interval; never split it.
The implemented standalone SPI configuration and clock methods send their
commands and return accepted values and verified INFO without reserving them.

External selection requires a coordinator implementing the
[shared coordinator contract](../../docs/host/architecture.md#spi-channel).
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
An INFO read, matching session ID, random sequence or quiet queue does not
prove that earlier traffic is absent.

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
[shared architecture](../../docs/host/architecture.md#opening-and-ownership).

Backend capability must be backed by evidence, not guessed from an OS name.
Record report-layout and I/O conventions, ordering and queue-loss behavior,
native wait bounds, suspend behavior and reconnect handling for each claimed
OS/backend combination. If a necessary guarantee is unavailable, reject the
affected operation or use only a permitted fallback, such as the total-wait
limit when suspend intervals cannot be determined. Fake tests do not establish
hardware behavior.

## CLI and delivery

The CLI parses and validates its options, selects a candidate and calls the
native library; it must not bypass session safety for resets or bus work.
Implement the [shared CLI contract](../../docs/host/architecture.md#host-command-line-tools),
including literal backend paths, a mandatory per-invocation path when multiple
candidates exist, explicit history and board settings, and safe JSON path
presentation. Saved configuration does not select an adapter implicitly when
multiple candidates exist. Read-only discovery remains available without
claiming an idle stream. Warn before Output or reset under unverified history.
Preserve accepted scan cells and reliable partial read data, and distinguish
unknown completion in diagnostics. Do not log addresses or payloads by default.

Implement the redesign in dependency order: first establish backend discovery
evidence and safe admission; then session request, lifetime and ordered INFO
handling; then shared bus preparation and physical-safety coordination; finally
adapt facades and CLI. While a target capability lacks its required evidence,
keep it unavailable rather than routing around the boundary. This changes
current direct-I/O and reset availability and CLI options where necessary;
update the README and examples when those changes actually ship.

## Verification gates

Before calling a part complete, add focused fake-backend tests and run the
relevant Python checks. At minimum:

- Discovery: zero, one and multiple candidates; wrong or unavailable layout;
  invalid channel INFO, session mismatch and `Rebooting`; assert no Output.
- Requests: interleaved channels; early Input; END handoff and write completion
  races; provisional responses; timeout, late Input, queue loss, interruption,
  close and session change. Verify outcomes and the absence of replay.
- Preparation: two handles with different I²C rates or SPI settings; state 3
  with an equal reported clock; failed INFO checks; preservation of a
  successful control result and no dependent bus work on failure.
- Safety: conflicting board masks, unavailable external-select owner,
  unverified response attribution, cleanup failure, uncertain clocks and
  reset affecting an unopened SPI channel. Assert blocked operations and no
  unauthorized reset.
- CLI and facades: path ambiguity and escaping, explicit history warnings,
  configured-board confirmation, unsupported operations, partial reads,
  interrupted scans and exit behavior. Compare any claimed upstream subset
  against the pinned versions in the shared architecture.

Run applicable [current-contract scenarios](../../docs/reference/openhidbus-conformance.md)
and record what was actually executed. Test real OS/backend and hardware
combinations separately, including reset and external-select fixtures; do not
infer their behavior from a fake or from another language.
