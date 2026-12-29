# Host architecture

This is a target design for Python, .NET and Rust host libraries. Shared
responsibilities and behavior do not require shared source code, package names
or concurrency primitives. The [protocol reference](../reference/openhidbus-protocol.md)
defines the wire contract; the [host reference](../reference/openhidbus-host.md)
provides implementation guidance. The
[shared design](architecture.md#shared-hid-and-message-stream-design) describes
the HID and message-stream boundaries used on both sides.

The target is not a claim that every language implements it or that a backend
has passed protocol or hardware conformance tests.

## Contents

- [Layers](#layers)
- [Host session and channel lifetime](#host-session-and-channel-lifetime)
  - [Request and response flow](#request-and-response-flow)
  - [Opening and ownership](#opening-and-ownership)
- [Normal operation and recovery guidance](#normal-operation-and-recovery-guidance)
- [Errors and recovery](#errors-and-recovery)
- [Logical host APIs](#logical-host-apis)
- [Host command-line tools](#host-command-line-tools)
- [Language bindings and evidence](#language-bindings-and-evidence)
- [Proposed language API mapping](#proposed-language-api-mapping)
- [Design verification scenarios](#design-verification-scenarios)

## Layers

![Host layers connect applications through language APIs to adapter information, I2C and SPI channels, a shared host session and a HID or direct USB backend. The session handles request tracking and framing; the backend carries Feature and interrupt reports. A thin wrapper is optional. Pure codecs support these components. The OpenHIDBus adapter is the physical hardware.](../diagrams/host-architecture.svg)

| Layer | Responsibility |
| --- | --- |
| Application and CLI | Select the adapter and operation and present results; the CLI calls the library. |
| Language API | Expose idiomatic lifetimes, operations and errors; optional compatibility facades preserve transaction semantics. |
| Adapter information | Expose validated Identity, System Reset status and I²C/SPI INFO snapshots through the session. |
| I²C and SPI channels | Validate addresses, settings, capabilities and limits; prepare settings, encode commands and interpret results. |
| Host session | Manage one interface, discovery and session changes; serialize channels, allocate sequences, frame and route messages, correlate responses and apply deadlines. |
| Codecs | Encode and validate reports, frames and messages independently of USB, OS handles, CLI and application policy. |
| Backend integration | Use an existing HID library or direct USB library for discovery and Feature and interrupt I/O. An optional thin wrapper normalizes report IDs and surfaces available I/O, disconnect and queue errors, without deciding bus or recovery policy. |

These are logical boundaries, not a required directory layout. *Backend* means
the selected HID or direct USB library and any thin wrapper, not a new driver;
verify each platform separately. Both paths use control transfers for Feature
reports and interrupt endpoints for channel traffic; neither substitutes
control-endpoint Input or Output for that traffic. The required
`GET_REPORT(Input)` stall departs from HID 1.11; check its effect on each
OS/backend combination rather than claiming general HID class compliance. Bus
codecs may live with channel modules if independent of the backend and
application code. For the current Python implementation and targets, see the
[Python project](../../host/python/README.md) and its
[architecture](../../host/python/architecture.md).

Adapter information is read-only and shares the host session and validated
state with the bus channels; it is not a protocol channel. Feature reports are
individual snapshots, not an atomic adapter-wide view. Surface failed reads
instead of presenting stale data as fresh. Information reads do not start bus
transactions or reset the adapter.

## Host session and channel lifetime

![The host session sends Feature reads separately from channel Output. A shared Input reader checks the channel, outstanding request and END handoff before reassembly. A validated response remains provisional until the END submission and delivery evidence are reconciled.](../diagrams/host-architecture-session.svg)

### Request and response flow

Feature reads use the control path; channel Output and Input use interrupt
reports. The [host reference](../reference/openhidbus-host.md) details
[sending requests](../reference/openhidbus-host.md#sending-requests),
[reading results](../reference/openhidbus-host.md#reading-results) and
[handling failures](../reference/openhidbus-host.md#handling-failures).

Each channel owns its operation gate, sequence, outstanding request, response
assembly, confirmed settings and pending INFO checks. Hold the gate through
preparation and bus work, and register the request before Output; normally at
most one request is outstanding per channel. Independent channels can progress
concurrently within backend capacity; do not hold a session-wide state lock
while waiting for a channel response.

Input dispatch, END-handoff coordination, write completion and deadline
handling must progress while the caller holds the channel operation gate.
They must not wait to acquire that gate or run blocking INFO reads or user
callbacks on the shared Input reader. Coordinate request-state updates without
holding a state lock across a response wait or backend call.

The target isolates potentially blocking native reads, writes and Feature reads
in workers from the request owner, deadline arbiter and shared state. A backend
with independently verified bounded calls may instead provide the same
guarantee directly. Before admitting channel Output, reject a backend if
neither approach can provide the finite response-wait result and preserve
uncertain I/O as described below. An unbounded native call is not cancelled by
this design. Worker and handle capacity must be reserved before Output;
exhaustion rejects new work rather than blocking its deadline or creating
unbounded workers. Worker isolation must also keep the arbiter runnable while
native code is blocked: a thread is insufficient if a binding can hold a
runtime-wide lock indefinitely. Establish that property for the actual binding
or use an isolation boundary that provides it. Admission also requires a
backend path on which a transport-failure INFO read can actually be issued
safely despite an outstanding native call. A separate handle or worker alone
is not evidence that concurrent access is safe or that old traffic is
excluded. Reject a backend before Output when those guarantees are unavailable.
Existing implementations may not yet satisfy this target.

After admission, preparation and request registration, the arbiter starts the
response deadline and suspend-inclusive total wait limit immediately before
the first Output submission, as specified by the host reference. Submission
on the worker path must hand off without waiting for the native call; any
bounded-call alternative must leave the arbiter independently runnable. Timers, Input
dispatch, write-completion notifications, session failure and close compete
through a short-held request-state lock; no worker owns that lock or the
channel operation gate while inside native I/O. The arbiter samples the
applicable deadline under the lock before committing any response: a response
is committed only if fully validated, its END delivery reconciled, and the
commit occurs before the applicable limit. A late event cannot replace an
already published outcome. A session-end event processed before expiry reports
session end and unknown completion; if the applicable limit has already
elapsed, timeout wins. A previously committed response remains known. Output
handoff and deadline transitions are ordered under that lock: after failure or
expiry, no queued Output whose handoff has not begun may be handed off. An
earlier handoff remains uncertain even if the native invocation starts or
returns later. The total-wait timer uses a clock that advances through USB
suspend, and uses the reference's suspend policy for the separate response
deadline. These guarantees assume the host process, deadline clock and
scheduler remain operational; they are not hard real-time guarantees against
process death or indefinite OS scheduling suspension.

When a limit wins, the arbiter records a transport failure and completion
unknown exactly once, wakes the caller and issues the required INFO read on
the independently safe path. A read that was issued but remains blocked is
reported as a failed INFO check within a finite diagnostic limit on an
independent timer; that limit starts at the failure event and uses a
suspend-inclusive clock. Enqueuing work without entering the backend read does
not count as issuing it. If an unforeseen failure makes the read unsafe to
issue, explicitly report that it was not attempted and why. Do not equate
that report with the required attempt or claim the requirement was met. Keep
the affected use quarantined and surface the limitation. The check cannot delay
the response-wait result indefinitely. If a single API return contains both,
it returns no later than that additional finite limit. Preserve any original
result and report the diagnostic separately. The caller's channel
gate may be released only after a durable quarantine replaces its admission
protection. Neither native cleanup nor a user callback can block delivery of
the response-wait result; any remaining physical-safety cleanup proceeds
separately under the external-select restrictions. Expose pending cleanup and
deliver any later failure through a separate observable diagnostic, without
revising the original outcome. The session owns this diagnostic until it has
been observed or explicitly reported as undeliverable on shutdown; closing a
channel handle cannot silently discard it. That quarantine
retains the request, worker, handle, buffers, provisional response and all
submitted-write evidence; it prevents later Output wherever an old call or
queued frame could interfere. A worker's eventual completion is reconciled
under the state lock but never changes the already reported outcome. Neither
timeout nor caller consent proves the write stopped, permits another fragment,
or removes the quarantine.

Quarantine the whole interface if the backend cannot isolate the affected
channel, shared reader, handle or Output ordering; otherwise unaffected
channels may continue within independently established backend capacity.
Reclaim a worker or close/reuse its handle only after native calls have
returned and backend delivery evidence plus the applicable recovery and
old-traffic boundaries permit it. If that evidence never arrives, retain the
quarantine indefinitely or reject reuse; a new handle or session alone is not
proof that old host-buffered Output cannot arrive. Do not retry or reset
implicitly. A process-isolated worker is acceptable only if its termination
also cannot be mistaken for cancellation or exclusion of queued traffic.

The session submits each channel's Output fragments in index order and ensures
the adapter cannot receive them out of order or more than once. The backend
must provide that guarantee, or the session must establish equivalent evidence.
Completion of independently submitted asynchronous writes alone is not such
evidence. If ordering cannot be established, reject fragmented requests before
Output; frames from different channels may still interleave. An uncertain
write does not authorize another fragment or a retry. Continue only when the
backend establishes that all prior fragments arrived exactly once in order and
no earlier write can still arrive.

The shared Input reader identifies the channel before buffering fragments.
After a channel transport failure, discard its late Input while no new request
is outstanding. Otherwise check for an outstanding request and begun END
handoff: unsolicited Input or Input before that handoff is a transport
failure, not proof of non-execution. The session coordinates Input dispatch with
the sender's END-handoff transition so both observe the same ordering: if early
Input is observed first, stop further Output on that channel and prevent a
later END handoff. This also applies when START and END share one frame.
Account for earlier writes and stale traffic before a later START; do not assume
cancellation removed a queued frame.

The session manages Input queue admission using the backend's established
capacity and any known buffered traffic. Before admitting more requests, count
buffered frames and the maximum remaining response frames once each, including
possible recovery or handover traffic. When capacity is unknown, continuous
reading and one outstanding request per interface reduce pressure but do not
prove losslessness. Report the limitation and reject use when losslessness is
required but cannot be established. Reported overflow or proven loss fails
every channel whose response could occupy that queue; preserve their unknown
outcomes and attempt the required INFO reads. Do not infer queue loss from a
generic I/O error. See the [queue guidance](../reference/openhidbus-host.md#sending-requests).

After END handoff begins, the channel reassembles and validates the response,
including sequence, command and target, but keeps it provisional until the END
submission has a terminal result and its delivery evidence is reconciled. If
the deadline expires first, report unknown completion rather than a committed
result. Attempt required INFO checks, notify affected callers and preserve
reliable progress. The caller decides whether to continue or recover within
the applicable restrictions. Do not split, retry or substitute operations to
fit a backend.

If a provisional `OK` for a clock, channel reset or SPI configuration could
belong to the request, retain it and the unresolved delivery evidence in the
channel state and block further channel requests. Still attempt the INFO read
required after transport failure. If later evidence attributes the response
to the command in the same session, perform its post-command INFO check after
attribution; if attribution is excluded, discard the candidate. Do not change
the outcome already reported to the caller. If attribution remains unresolved,
leave the channel unused or establish a new session and exclude old traffic.
Caller acceptance of uncertainty cannot waive the possible pending check.

A backend I/O timeout ends one call, not necessarily the request. Keep the
adapter preparation limit, host response deadline, total wait limit and
backend I/O deadline distinct as described in
[sending requests](../reference/openhidbus-host.md#sending-requests). A
backend that cannot bound a native call must expose that limitation; the
isolated response-wait result is not a claim that the call was interrupted.

The session also owns the host-side USB power policy while requests are
outstanding. Where the backend can do so, it keeps the interface active or
resumes it, and releases that hold once no request needs it. The backend
exposes the OS mechanisms and their limitations; the session does not assume
adapter remote wakeup. If reliable suspend intervals are unavailable, prevent
suspend when that is guaranteed or use the suspend-inclusive total limit alone.
If an interface cannot be resumed, retain outstanding work until its applicable
limit or a session failure, then report unknown completion. A failed power
operation is surfaced, not treated as proof that pending I/O stopped.

### Opening and ownership

Open revalidates the candidate, derives channel IDs from validated identity and
creates one host session and Input reader per adapter, shared by its handles.
The user must prevent other software, including WebHID clients, from accessing
the interface: competing access can disrupt traffic or leave outcomes
uncertain. OS permissions or exclusive open may help, but are platform
dependent. A process-local lock or declaration cannot exclude other programs;
no host library provides a broker. Rust's experimental in-process handover
token neither coordinates ownership nor proves old traffic is absent.

Invalidate the session and its handles on session change or disconnect;
closing one channel handle leaves the others open. Opening does not necessarily
start a new USB session or exclude earlier traffic, and a matching session ID
does not prove synchronization. The caller must explicitly decide how to handle
unknown history. See [discovery](../reference/openhidbus-host.md#opening-an-adapter),
[recovery](../reference/openhidbus-host.md#recovery) and
[USB sessions](../reference/openhidbus-protocol.md#usb-sessions).

The session also detects a possible change when `CLOCK_NOT_SET` is unexpected
or validated INFO shows state 3 after a confirmed clock for that channel, even
if the ID matches. Expected state 3 before a channel's first clock preparation
is not itself a change. On suspicion, stop new and unsent Output on every
channel, account for submitted writes and rediscover before further writes.
Preserve committed peer results and any unresolved outcomes. If a change is
established, invalidate the old session and report unresolved requests as
completion unknown. Until a new session is established, do not discard known
same-session pending checks or restrictions merely because the ID matches or
the caller accepts uncertainty. Apply the
[session-change guidance](../reference/openhidbus-host.md#detecting-a-session-change)
and old-traffic boundary before resuming; if the necessary evidence is
unavailable, leave the affected use blocked.

For a host-directed System Reset or USB reset, establish an interface-wide
admission barrier and continue tracking admitted work. Stop further Output,
including unsent fragments, before reset. Assess all affected SPI channels,
including unopened ones, and notify their owners as described in
[recovery](../reference/openhidbus-host.md#recovery). If safety cannot be
established, do not reset: release the barrier but keep unsafe channels
blocked. Notify owners of an externally initiated reset when detected and
re-establish safety before reuse. Recovery never automatically replays work.

## Normal operation and recovery guidance

This project-wide policy applies to host libraries, applications and CLI
frontends. It is a design target; the language-specific documents identify
what is currently implemented.

- Use validated current INFO, state, capabilities and settings for each
  operation. If the caller does not request a change, retain the current I²C
  clock and SPI clock and configuration rather than restoring a remembered or
  startup setting. On a ready channel, do not send a clock command solely
  because this host has no local clock history. Honor explicit settings and
  limits subject to capability and safety checks. Prepare and confirm the clock
  when the protocol requires it, including state 3, even if the numeric clock
  is unchanged.
- A valid current setting that differs from an earlier value is not by itself
  a bus fault or a reason to warn or reset. Do not emit routine per-command
  history-difference warnings. Still invalidate cached preparation and enforce
  session, capability, ownership and recovery checks when required; do not
  suppress an actual session change, error or unsafe condition.
- When a bus operation fails, preserve its status, reliable progress and any
  unknown completion for the caller. Applications and CLIs must explain the
  failure and suggest an appropriate operator action. For an inhibited
  channel or persistent fault, explain whether the user can consider a reset
  at the recovery boundary allowed by the host reference, after assessing the
  affected hardware. If reset is unsafe or unsupported, report that limitation
  and leave the affected channel blocked as required. A scan NACK or temporary
  resource contention does not by itself call for a reset.

Never reset automatically or automatically replay a potentially executed
operation. INFO, matching settings and a new session do not establish that old
requests or responses are absent. An accepted unverified-history policy remains
subject to that uncertainty; avoid routine warnings, but keep the risk in help
and documentation and expose actual failures. A verified handover must still
check its stated evidence and reject contradictions.

## Errors and recovery

Expose local validation, peer errors, transport failures and unknown completion
as distinct outcomes. Preserve reliable progress and any INFO or cleanup
failure alongside the original result. Resolve each request once even when
response, deadline and close race; notify every channel affected by a shared
failure. The library never automatically replays, resets or reboots.

All language bindings and backend wrappers follow the same privacy policy:
diagnostics may record status, channel state, session changes and counters,
but do not log bus payloads or target addresses by default. Explicitly
requested read results are application output, not default logging. Treat
backend paths and other device identifiers as potentially sensitive.

Follow the host reference for
[failure handling](../reference/openhidbus-host.md#handling-failures) and
[recovery](../reference/openhidbus-host.md#recovery), including pending
checks, uncertain traffic and board-wide reset safety.

### Close and interruption

Cancellation APIs and cancellable native HID calls are not required. Closing a
channel handle prevents new calls and waits for its admitted calls to complete
or fail; each caller receives its own outcome. Calls racing with close are
either admitted and tracked or rejected as closed. Other handles remain usable
subject to channel and interface quarantine. Response waiters receive their
finite outcome even if a native call remains blocked; close itself may remain
unbounded while retaining the handle. Never claim the deadline interrupts I/O
or that close cancels it.

Close or interruption does not roll back submitted I/O. If the session remains
open, retain a pending request until it resolves or its deadline; do not release
the channel for a replacement while awaiting its response. If the session ends
without a committed response, report unknown completion. A committed response
remains known even if a later INFO check or external-select cleanup fails;
report that failure separately. Session close prevents new calls and invalidates
handles. After transport failure, continuation requires the caller's direction
under the applicable uncertainty.

## Logical host APIs

These language-neutral signatures describe proposed OpenHIDBus-native
capabilities, not existing method names or a wire change. Bindings may use
idiomatic names, resource management and errors; their handles share the
session and validated channel state. The [language API mapping](#proposed-language-api-mapping)
distinguishes compatibility surfaces from OpenHIDBus extensions.

### Session and adapter information

```text
discover()                                    -> AdapterCandidates
open(candidate, history | management_only)    -> HostSession
session.information()                         -> AdapterInformation
session.i2c(channel)                          -> I2cChannel
session.spi(channel, board_polarity_mask, selection_safety) -> SpiChannel
session.reset_usb(reset_safety)               -> ResetOutcome
session.request_system_reset(reset_safety)    -> ResetOutcome
session.close()

information.identity()                        -> DeviceIdentity
information.read_system_status()              -> SystemStatus
information.read_i2c_info(channel)             -> I2cInfo
information.read_spi_info(channel)             -> SpiInfo
```

`history` selects the handling of earlier session traffic; the user is
responsible for [exclusive access](#opening-and-ownership). A `management_only`
open permits information reads and an explicitly requested adapter-wide reset,
but no channel Output. It is not a guarantee that the session cannot change
device state: a reset affects the adapter. Information calls themselves do not
reset it. Before any protocol write, including a System Reset Feature write,
complete the protocol's [discovery](../reference/openhidbus-protocol.md#discovery),
including report-declaration checks. A read-only management open may not have
gathered that evidence; complete discovery before the write. Information calls
return validated snapshots, not proof that the stream is idle.
Order INFO reads and state commits per channel: an older or
ambiguously ordered observation cannot overwrite a newer confirmed state or
satisfy a post-command check. Submit each such check after the command response
without blocking the shared Input reader.

Validate channel numbers against Device Identity. SPI handles share a trusted
board-wide polarity mask and require separate
[physical-safety evidence](../reference/openhidbus-host.md#spi-configuration);
unverified safety does not permit exchanges, configuration changes or resets.

For an adapter-wide reset, `reset_safety` supplies board-specific assurance for
every affected SPI channel, including channels without open handles. A
declaration of no external selects covers only the declared channel; otherwise
the caller or backend supplies the corresponding owner and safety evidence.
The session performs the interface-wide barrier and assessment described in
[opening and ownership](#opening-and-ownership); the CLI passes the evidence
through the library rather than resetting the backend directly.

At startup, discover and validate the selected adapter with a `management_only`
open, collect and check the assurances, then issue the explicitly requested
reset. Report refusal, accepted request or uncertain outcome without repeating
it. Keep channel Output stopped through recovery. On session change or
disconnect invalidate old handles; after an uncertain reset, do not treat them
as safe to reuse. Rediscover and identify the intended adapter before admitting
channel Output. A new session alone neither excludes old host-buffered traffic
nor resolves an earlier operation's outcome.

The two reset kinds have different recovery boundaries:

- **USB reset:** An accepted request does not itself prove a usable new session.
  Follow the caller's history policy and the
  [recovery guidance](../reference/openhidbus-host.md#recovery); a reset alone
  does not establish verified history.
- **System Reset:** Before writing, stop channel Output and exclude earlier
  System Reset writes, including writes that could still arrive. The protocol
  permits this reset before excluding earlier channel traffic, but requires
  excluding old traffic before using the new session. An `unverified` history
  choice cannot waive that boundary. Follow the
  [ownership rules](../reference/openhidbus-protocol.md#usb-sessions).

  A completed reset write confirms acceptance, not completion. A later valid
  `Ready` from the same adapter confirms restart after an accepted write or an
  observation of `Rebooting`. A changed session ID alone does not. If
  acceptance is uncertain, `Ready` alone does not prove that the write was
  accepted or completed. Keep Output stopped until completion is confirmed, or
  reliable evidence establishes that the write was not accepted and cannot
  still arrive. Otherwise stop and report the uncertainty; a separate
  caller-authorized recovery must follow the
  [reboot guidance](../reference/openhidbus-host.md#recovery). Do not
  automatically repeat the write or assume a USB reset cancels an accepted
  reboot. See the [System Reset contract](../reference/openhidbus-protocol.md#system-reset-report-0x02).

### I2C channel

```text
i2c.read_info()                               -> I2cInfo
i2c.set_clock(rate_hz)                        -> ControlResult
i2c.transfer(address, write_data, read_length, rate_hz?) -> BusResult
i2c.read_counted(address, write_data, rate_hz?) -> BusResult
i2c.probe_write(address, rate_hz?)            -> BusResult
i2c.probe_read(address, rate_hz?)             -> BusResult
i2c.reset()                                   -> ControlResult
i2c.close()
```

`transfer` performs one write, read or combined transaction; empty transfers
are rejected, not converted into probes. Count-prefixed reads and explicit
probes require the corresponding capabilities. Validate addresses and limits
as specified by the [protocol](../reference/openhidbus-protocol.md#i²c-transfer).

Document for native API callers that a read-direction probe can leave a target
holding the entire bus even when INFO reports ready. An ACK does not identify a
device, and `BUS_ERROR` or `BUS_TIMEOUT` does not mean no device is present.
If later operations persistently report `BUS_BUSY`, stop probing and use a
board-specific recovery procedure; an adapter or USB reset is not guaranteed to
free the bus. See [I²C sentinel transfers](../reference/openhidbus-host.md#i2c-sentinel-transfers).

Capture an exact I²C rate with each operation and hold the channel gate through
clock preparation, INFO and bus work. Reject rates outside 1 Hz to 1 MHz
locally; the caller must select a rate safe for the bus. An omitted rate uses
the current validated clock captured under the gate; on an eligible ready
channel, do not send a clock command solely to establish local history. Set a
requested different rate, or set the intended rate in an expected state 3 even
when it matches the reported clock. Handle unexpected state 3 as a possible
session change before clock preparation. Check INFO after the command before
bus work. Do not send a clock command to an inhibited or resetting channel
merely to establish history. Track clock state and invalidate it after a session
change or uncertain outcome. A standalone `set_clock` does not reserve the rate
for handles with an explicit rate. If preparation fails, preserve its result
and send no bus operation.
Unverified observations do not prove the channel is idle or old traffic absent;
apply the [host reference](../reference/openhidbus-host.md#preparing-a-channel)
to handover and reset decisions.

### SPI channel

```text
spi.read_info()                               -> SpiInfo
spi.set_clock(ceiling_hz)                     -> ControlResult
spi.set_config(configuration: SpiConfiguration) -> ControlResult
spi.set_external_select_coordinator(coordinator)
spi.exchange(request: SpiExchangeRequest)     -> BusResult
spi.reset()                                   -> ControlResult
spi.close()
```

```text
SpiConfiguration:
    board_polarity_mask, automatic_select_disabled, three_wire_enabled,
    post_transfer_delay_us, word_delay_us

SpiExchangeRequest:
    configuration?: SpiConfiguration, clock_ceiling_hz?,
    chip_select, mode, bit_order, select_active_high, duplex,
    write_data, read_length, fill
```

Capture the complete configuration and clock ceiling with each exchange. If
configuration is omitted, use the validated current settings under the channel
gate without changing them. If a ceiling is omitted, use the reported current
clock. An unsupported or unsafe current configuration must be rejected.
Validate the request and trusted board-wide polarity mask before preparation;
reject a conflicting direct `set_config` as well. Hold the channel gate
through setting changes, their INFO checks and the exchange. A standalone
configuration call does not reserve settings for a later exchange. One call
is one exchange and, with automatic select, one select interval; full-duplex
write and read lengths need not match.

When no ceiling is requested, a ready channel uses its current clock under the
chosen history policy without a clock command solely to establish local
history. For an explicit ceiling, reuse a confirmed clock for the same ceiling
in the same session only while the association still describes the current
confirmed channel clock. The association belongs to the channel, not a handle:
a later confirmed clock command, including a standalone `set_clock`, replaces
it for every handle. A standalone command does not reserve the clock for a
later exchange. Otherwise set the requested ceiling and check INFO again.
Invalidate the association after a session change, uncertain outcome, failed
check or loss of the evidence required by the chosen policy. With unverified
history, an accepted confirmation can be stale and is not proof of
synchronization. If preparation fails, send no exchange and preserve the control
result and INFO-check failure.

With automatic select disabled, an exchange also requires an external-select
coordinator supplied by the caller or backend. The logical coordinator contract
is:

```text
coordinator.prepare_exchange(request) -> selection and first-edge assurance
coordinator.finish_exchange(request, outcome) -> success or error
coordinator.notify(event)             -> success or error
outcome = not_executed(error) |
          peer_result(BusResult, attribution) |
          completion_unknown(error)
attribution = established | unverified
```

`prepare_exchange` provides the selection and first-edge assurances in the
[host reference](../reference/openhidbus-host.md#spi-configuration). Hold the
channel gate through `finish_exchange`, including cleanup after potentially
effective preparation or an uncertain result. On response-wait failure,
quarantine may replace the gate only as described in
[request and response flow](#request-and-response-flow); pending cleanup must
not block delivery of the finite result. Preserve the original outcome and any
cleanup failure; block reuse when safety cannot be confirmed.

Before calling `prepare_exchange`, the session must establish that neither
earlier SPI work nor old host-buffered Output can still produce clocks on that
channel, including after an unanswered automatic-select exchange. A new session
plus exclusion of old host-buffered traffic, or equivalent evidence, can
establish that boundary. An inactive select, INFO, caller consent or a new
session alone cannot. Carry physical uncertainty across close, disconnect,
handover and session change; reopening does not disarm hardware. Before a new
owner exchanges, changes SPI configuration or resets the channel, require
board-specific evidence that external selects are inactive and disarmed with
no pending rearm. If the evidence is unavailable, block those operations.

`not_executed` describes the exchange, not physical effects of preparation;
use it only when execution is excluded by delivery and ordering evidence,
including any stale Output. For an outstanding request that fails or loses
its session, still report completion unknown to its caller as required by the
host reference; delivery evidence is separate.
Pass `established` only when available evidence attributes the committed
response to this exchange; otherwise pass `unverified`. A peer result with
unverified attribution, including `OK` or a no-execution status, may be stale
and does not establish that the current exchange has stopped. A valid
`INTERNAL` response also does not establish that clocks stopped. In either
case the coordinator needs independent board-specific evidence or the
uncertain-completion safety procedure before cleanup. Preserve the peer result
under the selected history policy and report physical or cleanup uncertainty
separately; do not silently retry or force deselection.

The coordinator is shared by channel handles and notified of aborts, resets
and session changes, including before a requested reset. Serialize replacement
with channel operations; replace it only after the owner confirms the select is
inactive and disarmed with no pending rearm. Callbacks must not block the Input
reader or wait for operations on their owning session; reject direct
same-session re-entry and expose unbounded waits. A binding unable to provide
the required coordination must reject external-select exchanges.

### Channel reset and restrictions

A channel reset is caller-directed and requires a board-specific safety
assessment. Reset cannot synchronize a stream or resolve earlier work; an
inhibited channel requires a synchronized stream before reset. For SPI, retain
a verified pre-reset INFO snapshot and the clock history needed to determine
the expected state. After `OK`, check fresh INFO against the expected session,
state, clock and every pre-reset SPI setting before another request. A failed
INFO read preserves the `OK` and leaves the check pending; follow the
[host reference](../reference/openhidbus-host.md#preparing-a-channel) for
bounded rereads and an inhibited channel.

If valid same-session INFO shows an SPI setting mismatch after a successful
reset, the session's channel state records a restriction for the rest of that
session. Leave the channel unused; neither later matching INFO nor
`SET_CONFIG` clears it. Preserve the snapshot, pending check and any known
session-long restriction across a trusted handover. A new session clears the
old session's restriction but does not itself exclude old host-buffered traffic
or establish physical safety.

### Results and shared rules

```text
BusResult:
    status, write_count (known count or unknown), read_count, data
ControlResult:
    status, accepted_values (when applicable), info_check
info_check:
    not_required | verified(snapshot) | failed(error)
```

`BusResult` preserves peer status and reliable progress; unknown write progress
is distinct from zero. Count-prefixed data includes Count. A lost response
reports unknown completion rather than a fabricated result.

`ControlResult` preserves the command result and its required INFO check,
including failure. A binding may raise an error containing both. Retain pending
checks while the session remains active; never resend a successful command.
Follow the [host reference](../reference/openhidbus-host.md#handling-failures)
for reconciliation and recovery. No operation is silently split or replayed.

## Host command-line tools

Python provides the reference frontend, with a bounded I²C/SPI CLI and read-only
information on Linux. .NET and Rust currently provide read-only subsets. The
[shared CLI profile](../../host/cli-profile.md) is a target, not a claim of
complete implementation or drop-in i2c-tools or spidev_test compatibility.
It preserves library-owned transaction, safety and recovery boundaries.
Python uses unverified history, does not coordinate other processes and rejects
USB reset until adapter-wide SPI safety can be assessed. SPI use requires a
verified board-wide polarity mask and no-external-selects declaration.

<a id="shared-command-syntax"></a>
<a id="cli-configuration"></a>
<a id="spi-payload-bytes"></a>
<a id="shared-output-and-exit-behavior"></a>
<a id="examples-and-discovery"></a>
The profile specifies [syntax and limits](../../host/cli-profile.md#shared-command-syntax),
[configuration and board confirmation](../../host/cli-profile.md#cli-configuration),
[payload encoding](../../host/cli-profile.md#spi-payload-bytes),
[output and exits](../../host/cli-profile.md#shared-output-and-exit-behavior),
and [examples](../../host/cli-profile.md#examples-and-discovery).

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](../../host/python/README.md) contains a pre-alpha library, direct HID support and fake-backed tests. It is not a drop-in replacement. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](../../host/dotnet/README.md) has a historical codec, current-protocol codecs, a read-only HidSharp/Linux path and experimental bus APIs requiring a caller-supplied backend and explicitly unverified history. No bundled channel-I/O backend is available. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](../../host/rust/README.md) has unpublished current-protocol codecs, Linux HIDAPI discovery/Feature access, a read-only CLI subset and experimental tracked I²C and automatic-select SPI APIs. Its explicit-path Linux usbfs backend uses `nusb` rather than HIDAPI writes and has not been hardware-validated. Channel reset requires caller-evidenced fresh or in-process handed-over history; an explicitly authorized System Reset write is also available. External-select coordination, cross-process handover and automatic recovery are not implemented. |

Use the same protocol scenarios and independently reviewed current vectors for each
implementation, with fake backends for framing, concurrency, error, close and
interruption paths. Separately test each OS/backend combination and hardware
fixture. The [conformance plan](../reference/openhidbus-conformance.md) is
not itself execution evidence; the existing
[historical corpus](../../tests/conformance/README.md) does not establish current
conformance. Record what was actually tested and do not infer cross-language,
OS or hardware compatibility from another implementation's results.

### Backend capability and evidence

These are current documentation and investigation targets, not conformance pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery, INFO decoding, conservative report-declaration checks and sysfs interface/endpoint checks have fake-backed tests | External ownership coordination is required; synchronous native calls may be unbounded | Not established for the current direct path |
| Python HIDAPI on Windows or macOS | Bus access requires a supported clock and validated report declarations; USB interface and endpoint properties are not checked | Exclusivity and wait behavior are unverified | Unverified |
| .NET HidSharp / Linux hidraw | Read-only candidate listing, report declaration checks and counted Linux x64/arm64 Feature reads implemented; USB interface and endpoint checks remain incomplete | Ownership and native waits are unverified | Unverified |
| Rust HIDAPI / Linux | Read-only discovery, report declaration checks and counted Feature reads implemented; endpoint checks remain incomplete | Unverified | Unverified |
| Rust nusb / Linux usbfs | Explicit USB path, report and active interface checks implemented | Claims the interface without detaching its kernel driver; hardware behavior unverified | Queue and ordering logic has fake-backed tests; suspend and reconnect on hardware unverified |

For each claimed combination, record tests for report ID and length
normalization, interrupt versus Feature I/O, descriptor or OS-parsed
capabilities, Output fragment ordering and delivery, exclusivity, native-call
deadlines, suspend timing, queue capacity and loss reporting, and
disconnect/reconnect with buffered traffic.
Record any OS-issued or deliberately probed `GET_REPORT(Input)`, its result
and whether interrupt traffic continues, as described in the
[conformance plan](../reference/openhidbus-conformance.md#what-a-result-shows).
Include the fixture, versions, outcomes and omissions; do not promote a fake
or one OS result to hardware or cross-platform evidence. See the
[Python backend status](../../host/python/README.md#hidapi-backend-status)
and [conformance evidence levels](../../tests/conformance/README.md#evidence-levels).

For the target architecture, missing mandatory report-layout evidence prevents
protocol writes, including channel Output and System Reset Feature writes;
OS-parsed capabilities may establish it where the raw descriptor is unavailable.
The user must ensure exclusive access regardless of whether the backend enforces
it. Follow the [deadline and queue guidance](../reference/openhidbus-host.md#sending-requests)
when suspend timing, native waits or capacity are unavailable. The target must
isolate unbounded calls or reject the backend before Output; do not promise
losslessness or an interruptible native call without evidence.

## Proposed language API mapping

The [language API profiles](../../host/api-profiles.md) specify proposed
subsets, OpenHIDBus extensions, compatibility limitations and test targets;
they are not claims of drop-in compatibility or implementation. The protocol
and host references govern wire behavior. Shared channel and session rules above
apply to all bindings, which must preserve transaction and safety boundaries.

<a id="python-compatibility-goal"></a>
<a id="i²c-api"></a>
<a id="python-smbus2"></a>
<a id="c--net-systemdevicei2c"></a>
<a id="rust-openhidbus-native-api"></a>
<a id="spi-api"></a>
<a id="python-spidev"></a>
<a id="c--net-systemdevicespi"></a>
<a id="rust-openhidbus-native-api-1"></a>
<a id="upstream-api-references"></a>
The profiles cover [Python routing](../../host/api-profiles.md#python-compatibility-goal),
[I²C](../../host/api-profiles.md#i²c-api), [SPI](../../host/api-profiles.md#spi-api)
and [upstream references](../../host/api-profiles.md#upstream-api-references).

## Design verification scenarios

The following are proposed host-level checks, not a record of executed tests:

| Area | Proposed checks |
| --- | --- |
| Session and ownership | Exercise ambiguous selection, handles sharing one session, INFO ordering, close and session change. Test expected state 3 before a first clock and unexpected state 3 or `CLOCK_NOT_SET` after confirmation, including matching IDs after power loss. Fence Output, preserve committed results and pending restrictions, and rediscover without assuming matching IDs prove continuity. Check history-policy risks without routine history-difference warnings or assuming exclusive access proves synchronization. |
| Channel settings | Interleave handles with different I²C rates and SPI settings. Check clock initialization, shared polarity and failure before dependent bus work. For SPI, alternate 1 MHz, 2 MHz and 1 MHz ceilings across handles; also interleave standalone clock commands and verify that stale associations are not reused. |
| External selection | Test direct and hardware-coordinated selection, callback re-entry, process loss, cleanup failure and later loss of safety assurance. Include a stale matching response accepted under unverified history while the current exchange is still clocking, plus uncertain completion and `INTERNAL`. |
| Request lifecycle | Race Input, END handoff, write completion, timeout and close. While a caller holds the channel gate waiting for a response, verify reader, write-completion and deadline progress, including another channel. Check both orderings of Input and END handoff, including single-frame requests: early Input prevents later END, while Input after handoff remains provisional until reconciled. Drop late Input after a channel failure with no new request; separately reject unsolicited Input and early Input for a new request. Include stale END, late control responses, independent-channel failures and shared queue loss; preserve outcomes and delivery evidence separately. |
| Blocked native calls | With a controllable clock and workers, block Output before and after END handoff, the shared Input read, and the failure INFO read indefinitely, separately and together. Advance to each applicable deadline and the diagnostic limit: the caller gets exactly one finite transport-failure/unknown result and a separately reported INFO outcome without releasing possibly effective I/O. Confirm a safe INFO read actually starts; separately force loss of that path and report it as not attempted, not a passed check. Race handoff against expiry in both orders: a not-yet-handed-off fragment never starts, while an earlier handoff may enter the native call late and remains quarantined. Check no replay and retained buffers and handle. Release a worker late and verify reconciliation cannot revise the outcome or admit a replacement without old-traffic evidence. Verify close and peer-channel races with both isolated-channel and interface-wide quarantine; reject exhausted worker capacity or an unsafe backend before Output. Exercise suspend-aware and total-limit-only timing, and a response/write completion just before, at and after the limit. These are proposed tests, not evidence of implementation. |
| Fragment ordering | Exercise a backend with established ordered, at-most-once delivery and one without it. Reject fragmented requests before Output when ordering cannot be established; do not send a later fragment after an uncertain write. Allow independently tracked channels to interleave. |
| USB power and Input capacity | Test hold/resume success, unsupported and failing power paths, and suspend-inclusive expiry. Exercise known queue capacity with multiple pending responses, unknown capacity and reported loss; verify affected callers, INFO attempts and no losslessness claim without evidence. |
| Recovery | Test explicit resets, including `RESOURCE_BUSY`, and both adapter-wide reset kinds with unopened SPI channels, unavailable owners and unsafe cleanup. Include changed, reused and ambiguous paths on return, fresh board confirmation and unattended failure without another reset. Verify `management_only` information reads do not reset or send channel Output; a reset needs explicit intent and safety assurance. A System Reset write also requires completed discovery, including report-declaration checks. |
| API mapping and results | Test routes, capability failures, transaction boundaries, partial progress and failed INFO checks. For .NET SPI, test immutable settings, invalid routes and fields, select and polarity, mode and bit order, quantized clocks, and alternating handles with different ceilings. Compare supported compatibility APIs against their pinned upstream versions, including SPI failure-time select behavior. |
| CLI contract | Test zero, one and multiple candidates; literal paths, old-selector collisions, JSON escaping and unrepresentable paths; path reuse and saved-board confirmation before Output or reset. Test history selection and guidance, deferred verified mode, explicit reset, UTF-8 payloads, the successful output examples, partial word and SPI reads, unknown counts, interrupted scans and exit classes across frontends. |
| Diagnostics and privacy | Capture default logs across library and backend errors and verify they omit target addresses and payloads. After a response returns, delay or fail external-select cleanup and check that its later diagnostic remains observable, including when a channel handle closes. |

Also verify these boundaries:

| Situation | Expected host behavior |
| --- | --- |
| SPI reset succeeds but INFO settings mismatch; later INFO matches or the owner hands over | Keep the channel unused for the session; do not send corrective `SET_CONFIG`. Preserve the known restriction across handover. |
| A provisional control `OK` remains unattributed at timeout | Report unknown completion and attempt the transport-failure INFO read, but block later requests. If attributed, perform the post-command check after attribution; if excluded, discard the candidate. If unresolved, caller consent does not unblock it. |
| An unanswered automatic-select exchange or old Output can still clock before external selection | Do not call `prepare_exchange` until earlier work and old Output are excluded. Test close, handover and new session with and without evidence; also require inactive, disarmed external selects with no pending rearm. |
| .NET SPI profile lacks safety evidence or current settings do not meet its profile | Reject before configuration changes or exchange, including when another handle changed the settings. Accept INFO's unsupported word-delay sentinel as no configured word delay. An explicit safe native configuration may precede a later attempt. |
| A read-direction probe is followed by persistent `BUS_BUSY` | Preserve the failure, do not probe again automatically, and give board-specific recovery guidance without promising that adapter or USB reset frees the bus. |

These are proposed checks, not evidence that the API or CLI profile is
implemented.

For System Reset, also exercise these proposed host-level scenarios:

| Situation | Expected host behavior |
| --- | --- |
| Earlier System Reset write may still arrive | Do not submit a new System Reset write. |
| Reset is accepted with earlier channel traffic not yet excluded; the caller selects `unverified` | Keep new-session Output blocked until old traffic is excluded, even after restart and re-identification. |
| Reset write completes, then `session_id` changes before detach | Keep Output blocked; the changed ID does not confirm reboot completion. A subsequent valid `Ready` from the same adapter confirms restart; still apply the old-traffic boundary. |
| Reset write times out, followed by `Ready`, with acceptance and delivery unresolved | Report the reset outcome as uncertain; do not resume Output or repeat the write. A subsequent `Rebooting` observation followed by valid `Ready` from the same adapter can confirm restart; still apply the old-traffic boundary. |
| Reset write fails and reliable delivery evidence shows it was not accepted and cannot still arrive | Report the failure; do not claim a reboot occurred. Any continuation or separate recovery remains caller-directed and subject to the applicable safety and history rules. |

Use the [transport](../reference/openhidbus-conformance.md#transport),
[request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle),
[SPI](../reference/openhidbus-conformance.md#spi), and
[ownership](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)
scenarios alongside these host API checks. Record actual backend and hardware
evidence separately.
