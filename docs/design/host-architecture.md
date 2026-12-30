# Host architecture

This target design defines how Python, .NET and Rust libraries share an
adapter safely. They share behavior, not necessarily code, package names or
concurrency primitives. The [protocol reference](../reference/openhidbus-protocol.md)
defines the wire; the [host reference](../reference/openhidbus-host.md) gives
implementation guidance. See the [system design](architecture.md) for shared
boundaries and [host implementation status](../../host/implementation-status.md)
for current bindings and backends. This target is not conformance evidence.

## Contents

- [Layers](#layers)
- [Host session and channel lifetime](#host-session-and-channel-lifetime)
  - [Request and response flow](#request-and-response-flow)
  - [Opening and ownership](#opening-and-ownership)
- [Normal operation and recovery guidance](#normal-operation-and-recovery-guidance)
- [Errors and recovery](#errors-and-recovery)
- [Logical host APIs](#logical-host-apis)
- [Host command-line tools](#host-command-line-tools)
- [Verification requirements](#verification-requirements)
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
the HID or direct USB library used by a host and any thin wrapper, not a new
driver. Each language implementation may use a backend suited to its supported
platforms. One backend is sufficient; it need not be portable across
languages or platforms, and runtime backend selection is not required.
Verify each supported platform separately. For example, the .NET discovery API
and CLI use HidSharp without backend selection; `--device` selects an adapter
path. HID and direct USB backends use control transfers for Feature reports
and interrupt endpoints for channel traffic; neither substitutes
control-endpoint Input or Output for that traffic. The required
`GET_REPORT(Input)` stall departs from HID 1.11; check its effect on each
OS/backend combination rather than claiming general HID class compliance. Bus
codecs may live with channel modules if independent of the backend and
application code. For the current Python implementation and targets, see the
[Python project](../../host/python/README.md) and its
[development guide](../../host/python/DEVELOPMENT.md).

Adapter information is read-only and shares the host session and validated
state with the bus channels; it is not a protocol channel. Feature reports are
individual snapshots, not an atomic adapter-wide view. Surface failed reads
instead of presenting stale data as fresh. Information reads do not start bus
transactions or reset the adapter.

## Host session and channel lifetime

![The host session sends Feature reads separately from channel Output. A shared Input reader checks the channel, outstanding request and END handoff before reassembly. A validated response remains provisional until the END submission and delivery evidence are reconciled.](../diagrams/host-architecture-session.svg)

### Request and response flow

1. **Admit:** Validate the session and channel, reserve backend capacity and
   register the request before sending Output.
2. **Send and receive:** Submit Output in order; assemble Input after END
   handoff begins. Keep the validated response provisional until END delivery
   evidence is reconciled.
3. **Resolve:** Commit the response before the deadline or report the
   applicable failure. Keep any required INFO check or quarantine in force
   before admitting further work.

The host reference details
[sending requests](../reference/openhidbus-host.md#sending-requests),
[reading results](../reference/openhidbus-host.md#reading-results) and
[handling failures](../reference/openhidbus-host.md#handling-failures).

#### Admission and ownership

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

Reserve two kinds of capacity before Output:

- **Native I/O.** Use workers for potentially blocking reads, writes and
  Feature calls, or independently verify that the backend's bounded calls
  provide the same guarantees. Keep the deadline arbiter runnable and retain
  uncertain I/O: a worker thread is insufficient if native code can hold a
  runtime-wide lock indefinitely. Reserve workers and handles; reject new
  work rather than delaying its deadline or creating unbounded workers.
- **Failure diagnostics.** Reserve capacity to safely start every required
  transport-failure INFO read within the diagnostic limit, even if a shared
  failure affects all outstanding requests. Account for blocked calls and
  other Feature work. A serialized path is suitable only if a blocked first
  read cannot strand the rest past that limit.

Admit fewer requests if necessary. Reject the backend before Output if it
cannot support even one request with a finite result and retained uncertain
I/O. Separate handles or workers alone prove neither diagnostic capacity nor
exclusion of old traffic.

#### Deadlines and result commitment

Start the response deadline and total wait limit after admission, preparation
and registration, immediately before submitting the first Output. The total
wait clock advances through USB suspend; the response deadline follows the
host reference's suspend policy. Worker handoff does not wait for native I/O;
bounded direct calls must also leave the arbiter independently runnable.

Use a short-held request-state lock to order Output handoff, Input dispatch,
write completion, expiry, session failure and close. A native I/O worker holds
neither this lock nor the channel gate during its call. Under the lock:

- **Response:** Check the deadline before committing. A response must be
  fully validated and END delivery reconciled before the applicable limit.
  Once committed, the result stays known.
- **Session end or expiry:** Report session end and unknown completion if
  processed before expiry; otherwise timeout wins. A late event cannot
  replace a published outcome.
- **Output:** After failure or expiry, do not hand off queued fragments.
  Preserve uncertainty for earlier handoffs, even if the native invocation
  starts or returns later.

These are not hard real-time guarantees: the host process, clock and
scheduler must remain operational.

A backend I/O timeout ends a call, not necessarily the request. Keep the
adapter preparation limit, host response deadline, total wait limit and native
I/O deadline distinct. Expose unbounded native calls: a finite response-wait
result does not mean the call was interrupted.

#### Timeout diagnostics and quarantine

When a limit wins, the arbiter records one transport failure with completion
unknown, wakes the caller and issues the required INFO read on the
independently safe path. The diagnostic has its own finite, suspend-inclusive
timer starting at failure. Enqueuing is not issuing: the backend read must
begin. Report a blocked read as a failed check by the diagnostic limit. If
issuing is unexpectedly unsafe, report that it was not attempted and why;
the requirement has not been met, and the affected use stays quarantined.
A combined API return is due by that additional limit; preserve the original
result separately from the diagnostic.

Release the caller's channel gate only after durable quarantine takes over
admission. It retains the request, worker, handle, buffers, provisional
response and all submitted-write evidence. It blocks Output wherever an old
call or queued frame could interfere. Reconcile late completion under the
state lock without revising the outcome. Neither timeout nor caller consent
proves that a write stopped, permits another fragment or lifts quarantine.

Native cleanup and user callbacks must not delay the response-wait result.
Continue physical cleanup separately under the external-select restrictions.
Expose pending cleanup and report any later failure separately. The session
owns that diagnostic until observed or explicitly reported as undeliverable
on shutdown; closing a channel handle cannot silently discard it.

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

#### Output ordering and Input validation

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

#### Shared Input failures

An interrupt endpoint halt is an interface-wide failure, even if the backend
can identify the last channel. Invalid Input that cannot reliably be assigned
to an advertised channel is also interface-wide. Invalid Input attributable
to one channel follows the channel-failure rules unless a shared failure is
known. For either interface-wide cause, fence all Output whose handoff has
not begun, retain evidence for earlier handoffs, discard partial Input and
report every unresolved request as completion unknown.
Attempt bounded INFO reads for each affected outstanding operation on the safe
Feature path, independently of interrupt I/O. Preserve committed results and
any applicable pending checks.

An unidentifiable report alone does not require a new session. Later
caller-directed use must pass the transport-failure continuation checks below.
For a halt, clearing it does not authorize reuse in the same session: require
a new session and the applicable old-traffic checks before resuming Output.
Do not automatically reset or replay. See the
[transport failure rules](../reference/openhidbus-protocol.md#transport-failures).

#### Provisional responses and control checks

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

#### USB power and resume

The session also owns the host-side USB power policy while requests are
outstanding. Where the backend can do so, it keeps the interface active or
resumes it, and releases that hold once no request needs it. The backend
exposes the OS mechanisms and their limitations; the session does not assume
adapter remote wakeup. If reliable suspend intervals are unavailable, prevent
suspend when that is guaranteed or use the suspend-inclusive total limit alone.
If an interface cannot be resumed, retain outstanding work until its applicable
limit or a session failure, then report unknown completion. A failed power
operation is surfaced, not treated as proof that pending I/O stopped.

On observed resume, the session owner:

1. **Gates Output.** Order the gate with handoff: hold every fragment not
   yet handed off, including END for an admitted request. Track earlier
   handoffs; do not assume cancellation. Keep Input and the original response
   budgets running.
2. **Revalidates.** On the bounded management path, check fresh INFO against
   Device Identity's session ID and look for unexpected clock or state
   changes. Tie the attempt to this resume. A later observed suspend, resume,
   reset, disconnect or other session change invalidates it. Order
   invalidation and reopening with Output handoff; stale or expired results
   cannot change admission.
3. **Reopens only on current success.** Release held Output only for requests
   still eligible under the original deadlines, delivery order and channel
   restrictions. A failure leaves Output blocked; on evidence of session
   change, follow rediscovery and old-traffic checks without releasing old
   fragments. A matching ID alone does not exclude buffered traffic.

See
[detecting a session change](../reference/openhidbus-host.md#detecting-a-session-change).

### Opening and ownership

Open revalidates the candidate, derives channel IDs from validated identity and
creates one host session and Input reader per adapter, shared by its handles.
The user must prevent other software, including WebHID clients, from accessing
the interface: competing access can disrupt traffic or leave outcomes
uncertain. OS permissions or exclusive open may help, but are platform
dependent. A process-local lock or declaration cannot exclude other programs;
an in-process handover token does not coordinate ownership or prove old
traffic is absent.

Invalidate the session and its handles on session change or disconnect;
closing one channel handle leaves the others open. Opening does not necessarily
start a new USB session or exclude earlier traffic, and a matching session ID
does not prove synchronization. The user is responsible for deciding whether
to operate with unknown prior history or establish a stronger handover. See
[discovery](../reference/openhidbus-host.md#opening-an-adapter),
[recovery](../reference/openhidbus-host.md#recovery) and
[USB sessions](../reference/openhidbus-protocol.md#usb-sessions).

#### Discovering and invalidating a session

The host session owner sets a finite elapsed-time deadline for each discovery
attempt, including rediscovery after a reset. It covers backend calls and
restarts after inconsistent snapshots; retries do not renew it. Apply the
[discovery gates](../reference/openhidbus-protocol.md#discovery) before writes.
Invalid channel INFO excludes only that channel, while a validated
session-ID mismatch restarts discovery. An invalid or failed reset-status
read cannot authorize channel Output; a `Rebooting` observation requires
waiting for return and restarting discovery.

Use bounded backend calls or isolated workers and an independent management
deadline, including when a Feature call blocks. On expiry, the session owner
reports one outcome, invalidates the attempt's results and fences its queued
work. Do not publish a late snapshot or install a session from an expired
attempt. Retain the handle and any potentially effective call under the
same ownership and quarantine rules as channel I/O. Reject a backend for
an operation if it cannot contain a late call or report the deadline
independently of that call.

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

#### Serializing adapter-wide reset

The host session grants one adapter-wide reset owner for System Reset,
including requests from management handles. Acquire ownership
before the interface-wide admission barrier, safety assessment and
earlier-write exclusion checks. Reject a competing reset request as already
in progress; do not queue it for automatic submission after recovery.
Retain ownership through recovery or transfer it to quarantine if acceptance
or completion is unresolved. Reopening must not bypass that quarantine. If
the owner refuses before submission, release ownership without clearing any
independent channel restrictions.

Host backends are thin HID wrappers: they carry OHBP reports only through the
platform HID API. They do not access USB devices directly, read OS device
trees, issue OS-level USB resets, detach kernel drivers or clear halts, and
cannot check USB interface or endpoint properties that the HID API hides. The
firmware System Reset restarts the adapter, which re-enumerates on USB and
starts a new session; recovery re-discovers it and may follow a changed OS
path only when the returning adapter is the sole candidate and its identity
fields match with a new session ID. Device Identity has no serial number, so
this confirms a compatible adapter rather than the same physical unit; keep
other identical adapters detached during recovery. Once an uncertain System
Reset attempt has returned and left ownership in quarantine, keep it there. An
externally caused USB reset or
re-enumeration neither cancels a pending reboot nor proves an earlier write
cannot still arrive. Keep Output fenced until the reboot uncertainty is
resolved and discovery, old-traffic and physical-safety checks permit reuse.
If recovery remains unresolved, keep ownership in quarantine and report the
limitation; do not queue another reset. See the
[recovery guidance](../reference/openhidbus-host.md#recovery).

The reset owner establishes the admission barrier and continues tracking
admitted work. Stop further Output, including unsent fragments, before
reset. Order the barrier with the
[external-select preparation handoff](#spi-channel): a preparation not yet handed off must not start
while the barrier is in force, even for an already admitted exchange.
Treat a preparation handed off before the barrier as potentially able to
assert or arm select, even if its callback has not started yet.

Assess all affected SPI channels, including unopened ones, and notify their
owners as described in [recovery](../reference/openhidbus-host.md#recovery).
Account for earlier preparation handoffs, active callbacks and pending
triggers. A snapshot showing select inactive is not sufficient if earlier
work can still assert or rearm it. Submit reset only when the board-specific
procedure establishes safety through reset; keep the barrier and the agreed
safety measures in force throughout. If safety cannot be established, do not
reset: release the barrier but keep unsafe channels blocked. Notify owners
of an externally initiated reset when detected and re-establish safety
before reuse. Recovery never automatically replays work.

## Normal operation and recovery guidance

This project-wide policy applies to host libraries, applications and CLI
frontends. It is a design target; the language-specific documents identify
what is currently implemented.

- Verified prior channel history is not a general prerequisite for ordinary
  bus access. A library or application may operate with unverified history,
  subject to the user's acceptance of its risks and any explicit authorization
  required by that API. The Python compatibility facades and CLI follow this
  model, like the Linux I²C and SPI tools. A verified handover is an optional stronger
  guarantee, not a requirement for every caller; it requires evidence, not
  just the user's assertion.
- This choice concerns traffic and state before ownership, not tracking
  operations within the current session. Continue to correlate requests and
  responses, preserve known outcomes and pending checks, and enforce
  restrictions and recovery boundaries. Some recovery actions require specific
  evidence even when the user accepts unverified history. Unknown prior history
  can make an accepted response stale or leave earlier work unresolved; current
  INFO, exclusive access and matching session IDs do not rule this out.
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

After a transport failure, the diagnostic INFO attempt reports a snapshot
from the failure investigation; it does not authorize reuse. Before handing off
any Output for a later caller-requested operation, the session owner must
validate a fresh INFO snapshot obtained for that continuation and verify
channel eligibility. Complete all known pending post-command checks against
their original expectations, subject to the explicitly authorized reset
path for a synchronized inhibited channel. Honor any unresolved provisional
control check, session-long restriction or delivery quarantine. A ready
snapshot and caller authorization do not prove that earlier work or traffic
is gone.

For a valid peer `BUS_TIMEOUT` or `BUS_ERROR`, preserve the status and
reliable progress. For transfer, exchange, clock and configuration commands,
require a fresh validated INFO before more channel work: resume ordinary
admission only if eligibility and settings are confirmed; if inhibited,
leave the channel unused or permit only a safe, caller-directed reset.
A failed channel reset remains inhibited; do not automatically repeat it.
A valid `INTERNAL` is also a peer result, not a lost response. Preserve its
status and progress, but keep the channel unavailable for bus work; neither
the response nor a fresh INFO read proves that hardware stopped safely.
Require a safe, caller-directed recovery with successful post-reset checks
before reuse, or leave the channel unused.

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
open(candidate, options)                      -> HostSession
session.information()                         -> AdapterInformation
session.i2c(channel)                          -> I2cChannel
session.spi(channel, board_polarity_mask, selection_safety) -> SpiChannel
session.request_system_reset(reset_safety)    -> ResetOutcome
session.close()

information.identity()                        -> DeviceIdentity
information.read_system_status()              -> SystemStatus
information.read_i2c_info(channel)             -> I2cInfo
information.read_spi_info(channel)             -> SpiInfo
```

Open options may select verified handover when supported, but need not require
verified history for ordinary bus access. Bindings may require explicit
authorization for unverified access; see their documentation for actual
defaults. The user is responsible for
[exclusive access](#opening-and-ownership). A `management_only` open permits
information reads and an explicitly requested adapter-wide reset,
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

For verified handover, the caller provides evidence for the same adapter and
session: exclusive ownership, exclusion of earlier writes and mistakable
Input, and channel eligibility. For each channel to be used, require
evidence that it has had no transport failure in that session. An otherwise
ready channel with a known sequence and no old traffic is not eligible for
verified same-session handover after such a failure. This does not bar
independently eligible channels. Retain the preceding sequence or evidence
the channel is unused, whether the clock was successfully set, any
session-long restriction, and the original expectations for each pending
INFO check. These include the command,
session, state and clock, plus accepted SPI settings or the verified
pre-reset settings where applicable. Compare fresh INFO against those
expectations before Output and use a nonzero sequence different from the
previous request's. An inhibited channel's reported clock does not say
whether it was set in the session; if that history is missing, do not reset
to discover it. Refuse verified use when required evidence is missing or
contradicted. Do not silently downgrade the policy or send a trial request;
see [sharing and handover](../reference/openhidbus-host.md#sharing-and-handover).

Validate channel numbers against Device Identity. SPI handles share a trusted
board-wide polarity mask and require separate
[physical-safety evidence](../reference/openhidbus-host.md#spi-configuration);
unverified safety does not permit exchanges, configuration changes or resets.

For an explicitly requested adapter-wide reset, open the selected adapter with
`management_only` and complete discovery. `reset_safety` supplies board-specific
assurance for every affected SPI channel, including those without open handles.
A declaration of no external selects covers only that channel; otherwise the
caller or backend supplies owner and safety evidence. The session performs the
[interface-wide barrier and assessment](#opening-and-ownership); the CLI passes
the evidence through the library. Hosts request System Reset, not USB reset:

![System Reset sequence: an authorized host writes once, then confirms the
identified returning adapter with a fresh Ready status. Uncertain acceptance
or an expired return limit is reported without replay.](../diagrams/host-system-reset.svg)

On session change or disconnect, invalidate old handles; an uncertain reset
does not make them safe to reuse. An observed USB reset or re-enumeration does
not itself establish verified history. Rediscover and identify the intended
adapter before admitting Output; follow the caller's history policy and the
[recovery guidance](../reference/openhidbus-host.md#recovery).

Before System Reset, stop channel Output and exclude earlier reset writes,
including any that could still arrive. Old channel traffic may be excluded
after the reset, but must be excluded before new-session Output, even under
`unverified` history. A new session does not resolve an earlier operation's
outcome. Follow the [ownership rules](../reference/openhidbus-protocol.md#usb-sessions).

Confirm restart only with `Ready` from the re-identified adapter, using a status
read submitted after write acceptance or a valid `Rebooting` observation in
the same recovery attempt. An earlier submitted read, a previous attempt's
observation or a changed session ID is insufficient. If acceptance is
uncertain, `Ready` alone proves neither acceptance nor completion. Keep Output
stopped until completion is confirmed or reliable evidence shows the write was
not accepted and cannot still arrive. Report refusal, acceptance or uncertainty
without automatically repeating the write. Do not assume a USB reset cancels an
accepted reboot; any separate recovery requires caller authorization and the
[reboot guidance](../reference/openhidbus-host.md#recovery). See the
[System Reset contract](../reference/openhidbus-protocol.md#system-reset-report-0x02).

Bound the write independently. When it returns or its deadline expires with
acceptance unresolved, start a finite elapsed-time return budget for
re-identification and confirmation. Discovery has its own limit and cannot
extend that budget. The CLI defaults to five seconds, which is a host wait,
not a USB detach requirement.

If confirmation expires when acceptance is possible, report acceptance evidence
and unconfirmed completion separately; do not report the reset as failed.
Tell the user automatic recovery could not confirm restart and manual
intervention is required: check the adapter or, when safe under the board
procedure, reconnect it or power cycle it. Keep Output blocked and quarantine
any write that may still arrive. Late evidence may inform a later caller
decision, but does not revise the reported outcome or resume Output. Neither
intervention nor reset undoes peripheral activity or excludes old host traffic.

Notify the user without waiting for a blocked native call or cleanup. Cleanup
may continue indefinitely after notification, retaining resources as necessary
and reporting cleanup failures; it must not indefinitely delay the report.

### I2C channel

```text
i2c.read_info()                               -> I2cInfo
i2c.set_clock(rate_hz)                        -> ControlResult
i2c.transfer(address: I2cAddress, write_data, read_length, rate_hz?) -> BusResult
i2c.read_counted(address: I2cAddress, write_data, rate_hz?) -> BusResult
i2c.probe_write(address: I2cAddress, rate_hz?) -> BusResult
i2c.probe_read(address: I2cAddress, rate_hz?)  -> BusResult
i2c.reset()                                   -> ControlResult
i2c.close()
```

`I2cAddress` is a tagged value: `SevenBit(value)` or `TenBit(value)`. The tag,
not the magnitude, selects the [target format](../reference/openhidbus-protocol.md#target-address).
For example, `SevenBit(0x50)` and `TenBit(0x50)` address different targets on
the wire. Check the range, advertised ten-bit support and operation
capability before clock preparation or channel Output. A read-direction probe
accepts only `SevenBit`, even if the channel supports ten-bit addressing.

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

Under the channel gate, finish any required clock and configuration commands
and their INFO checks before calling `prepare_exchange` or otherwise asserting
or arming external selection for the exchange. If a command or check fails,
do not call the coordinator to prepare selection or send the exchange.
With the required settings verified, `prepare_exchange` establishes the
selection and first-edge assurances in the
[host reference](../reference/openhidbus-host.md#spi-configuration) before
exchange Output. Before handing off the callback or otherwise initiating
selection, check the [adapter-wide reset barrier](#opening-and-ownership)
and record the handoff in the same ordered state transition. Do not hold a
session state lock while invoking the callback or waiting for it. If the
barrier wins, do not hand off the preparation. If the handoff wins, retain
it for the reset owner's safety assessment until the board-specific
procedure accounts for its possible effects. Do not change clock or
configuration between selection preparation and the exchange. Hold the
channel gate through `finish_exchange`,
including cleanup after potentially effective preparation or an uncertain
result. On response-wait failure,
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
including failure. A binding may raise an error containing both. When a
command's `OK` commits, the host session owner starts a finite elapsed-time
verification budget for the INFO check, including any rereads. Use bounded
calls or an isolated worker and a deadline that reports independently of
the native read. If verification fails or expires, return the command's
`OK` and the separate failed check; do not report the command response as
lost. The pending check replaces the admission gate before returning.
A result from an expired verification
attempt cannot satisfy the check or revise the reported outcome. Fence it
from current state and retain the handle if the call can still interfere.
A later bounded read may resolve the pending check while the session remains
valid and the read can be issued safely. Apply these outcomes to the initial
read and to any valid reread, in order:

1. A validated session change invalidates the old check and starts session recovery.
2. A verified same-session SPI settings mismatch after a successful reset bars
   the channel for the session, even if INFO also shows inhibition.
3. If INFO confirms the original expectations, allow the next eligible command.
4. If valid same-session INFO instead shows inhibition, do not mark the check
   verified or admit bus work. A synchronized host may send a caller-directed
   channel reset only when safe to attempt and no session-long restriction
   applies. Check that reset's own result and INFO before resuming.

Otherwise keep the channel blocked. Never resend a successful command.
Follow the [host reference](../reference/openhidbus-host.md#handling-failures)
for reconciliation and recovery. No operation is silently split or replayed.

## Host command-line tools

The [shared CLI profile](../../host/cli-profile.md) defines the target CLI.
It preserves library-owned transaction, safety and recovery boundaries and
is not a promise of drop-in i2c-tools or spidev_test compatibility.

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

## Verification requirements

Use the same protocol scenarios and independently reviewed current vectors for each
implementation, with fake backends for framing, concurrency, error, close and
interruption paths. Separately test each OS/backend combination and hardware
fixture. The [conformance plan](../reference/openhidbus-conformance.md) is
not itself execution evidence; the existing
[historical corpus](../../tests/conformance/README.md) does not establish current
conformance. Record what was actually tested and do not infer cross-language,
OS or hardware compatibility from another implementation's results.

### Backend admission and verification

For each claimed combination, record tests for report ID and length
normalization, interrupt versus Feature I/O, descriptor or OS-parsed
capabilities, Output fragment ordering and delivery, exclusivity, native-call
deadlines, shared-failure INFO capacity, suspend timing, queue capacity and
loss reporting, and disconnect/reconnect with buffered traffic.
Record any OS-issued or deliberately probed `GET_REPORT(Input)`, its result
and whether interrupt traffic continues, as described in the
[conformance plan](../reference/openhidbus-conformance.md#what-a-result-shows).
Include the fixture, versions, outcomes and omissions; do not promote a fake
or one OS result to hardware or cross-platform evidence. See the
[Python backend status](../../host/python/DEVELOPMENT.md#hidapi-backend)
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
| Same numeric address in both I²C modes; ten-bit features missing or a ten-bit read-direction probe requested | Encode distinct target forms when supported. Reject unsupported modes or invalid probe forms before clock preparation and Output. |
| Discovery keeps seeing inconsistent session snapshots, a Feature call stays blocked, or the adapter never returns after reboot | Stop at the applicable outer deadline. Reject late discovery results and keep channel Output blocked while reboot is unresolved. |
| Interrupt endpoint halts or invalid Input cannot be assigned to a channel, with requests pending on two channels and partial Input buffered | Fence interface-wide Output, discard partial Input, report both unresolved outcomes as unknown and attempt both INFO reads. Preserve a committed result on a third channel. Only the halt requires a new session on account of this failure alone. |
| A caller requests another operation after a transport failure whose diagnostic INFO showed ready | Read fresh INFO for the new admission and check the original pending expectations before Output. If fresh INFO shows inhibition, do not send bus work. |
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
