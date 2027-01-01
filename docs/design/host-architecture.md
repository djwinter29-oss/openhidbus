# Host architecture

This target keeps the host library a thin bridge from established I²C/SPI APIs
to the current protocol. It describes shared responsibilities, not code layout
or implementation evidence. The [protocol reference](../reference/openhidbus-protocol.md)
defines the wire; the [host reference](../reference/openhidbus-host.md) defines
host behavior. See the [system design](architecture.md) and
[implementation status](../../host/implementation-status.md) for boundaries
and current evidence.

The target has no cross-process handover or persistent recovery history. A
channel context keeps only its volatile last-sent sequence for the active
protocol session; it does not persist or transfer sequence history. A new
protocol session starts with no adapter-side sequence history, but old
host-buffered traffic must still be excluded before reuse. A backend must prove
Input/Output initiation ordering before sending any channel Output. It must
also establish a clean host-traffic boundary at first use and after uncertain
work or handle replacement; otherwise channel Output remains unavailable.
Backend-specific conformance still requires verification.

## Contents

- [Layers](#layers)
- [Shared interface and channel operations](#shared-interface-and-channel-operations)
  - [Thread safety and channel concurrency](#thread-safety-and-channel-concurrency)
  - [Request and response flow](#request-and-response-flow)
  - [Opening and ownership](#opening-and-ownership)
- [Normal operation and recovery guidance](#normal-operation-and-recovery-guidance)
- [Errors and recovery](#errors-and-recovery)
- [Logical host APIs](#logical-host-apis)
  - [Adapter control and information](#adapter-control-and-information)
  - [I²C channel](#i2c-channel)
  - [SPI channel](#spi-channel)
  - [Channel reset and restrictions](#channel-reset-and-restrictions)
- [Host command-line tools](#host-command-line-tools)
- [Verification requirements](#verification-requirements)
  - [Backend admission and verification](#backend-admission-and-verification)
- [Design verification scenarios](#design-verification-scenarios)

## Layers

There is no session manager. AdapterControl and channel APIs use one Backend.
Each `(Backend, channel report ID)` has one shared transient context for its
lock, last-sent sequence, response slot, channel state and fence; every facade
for that channel reuses it. The sequence value is discarded when that protocol
session/context ends and is never persisted or transferred to another Backend.
The Backend owns the device and shared endpoint I/O. No global
pending-request map is needed. A second Backend opened on the same physical
interface has independent state; the caller or deployment must ensure
exclusive ownership across all handles and processes.

| Component | Responsibility |
| --- | --- |
| Language API | Adapt supported I²C/SPI operations to language and SMBus/SpiDev-style calling conventions. |
| AdapterControl | Select/open the adapter, consume decoded information and authorize explicit adapter-wide reset/re-identification. |
| OHBP | Encode/decode Feature reports and channel messages; provide descriptive information, transaction validation, explicit controls and their confirmation. |
| Backend | Own one HID interface and coordinate shared report I/O. |

These are logical responsibilities, not a required module layout. Wire codecs
stay separate from I/O and board policy. Protocol channel handles retain one
shared transient context; external-select implementations and reset safety
evidence are supplied by the caller, not inferred by a decoder.

![Host components: a caller uses AdapterControl or an I2C/SPI channel API over one shared Backend handle.](../diagrams/host-architecture.svg)

## Shared interface and channel operations

One mutex per channel covers request preparation through required checks. All
facades share it, so calls on one channel serialize while independent channels
may run concurrently when hardware permits. Do not use an adapter-wide
transaction lock.

The shared channel API context owns this mutex; every facade for the same
`(Backend, channel report ID)` reuses that context. The Backend separately
coordinates shared HID writes, Input routing and lifecycle/reset admission.
Those transport locks must not become a second channel transaction lock.

Capture each operation's requested clock and SPI settings at admission. Hold
the channel mutex through validation and the dependent transfer. The Python
binding reads fresh INFO for every transaction and never configures implicitly;
I²C rates are exact expectations and SPI speeds are ceilings on the current
clock. Supplied SPI settings must match INFO. Other bindings that combine
configuration with a transfer keep its setting commands and mandatory INFO
checks under that same mutex. A standalone `set_clock` or `set_config` changes
channel state but does not reserve it for a later call; callers that compose a
setter and a separate transfer must coordinate with other users of that
channel.

### Thread safety and channel concurrency

The shared Backend handle coordinates its HID interface with short-lived
synchronization:

- An adapter-state mutex protects interface lifecycle and admission of active
  channel operations. Never hold it during backend I/O, response waits or
  caller code. This brief state lock does not serialize full transactions.
  Admission covers bus and configuration calls from before request preparation
  through result or error.
- A System Reset request atomically closes admission only when no channel
  operation or other reset attempt is active; otherwise it fails before
  writing. Once a reset attempt starts, the old Backend handle admits no further
  channel I/O, regardless of its outcome.
- Serialize interrupt Output writes in fragment order; release the writer
  lock before waiting for Input.
- Use one Input reader to route reports by data report ID. It must not wait on
  a channel mutex or perform blocking diagnostic work.

![Each channel has an independent lock and response slot with its own INFO and data report IDs. Channel data uses the shared Output writer; the Input reader dispatches by data ID to the corresponding slot.](../diagrams/host-channel-flow.svg)

### Request and response flow

Register one request and its nonzero sequence per channel before Output. Route
Input by data report ID, then match the response tuple to that request. The
backend and dispatcher must order Input observation against actual Output
initiation; a matching response remains provisional until terminal delivery
evidence permits it to be committed. A backend without that ordering must
refuse all channel Output. It may separately refuse multi-report requests when
it cannot guarantee ordered, exactly-once fragment delivery.

The report ID selects a channel, not a request. Tuple matching cannot prove
freshness while old traffic is possible. Keep the last-sent sequence only in
the active channel context; after `DUPLICATE`, the next `seq` must still differ
from it. If that context is lost while the same protocol session may continue,
block Output until a new protocol session and a backend-proven clean host-
traffic boundary are established. A new session resets adapter-side sequence
state, but does not by itself clear host-side queues. The host reference
defines detailed [request](../reference/openhidbus-host.md#sending-requests) and
[response](../reference/openhidbus-host.md#reading-results) handling.

### Opening and ownership

The Backend owns one opened HID interface and its Input reader. Discovery may
select an exact device path. Python's `get_adapter()` selects the first matching
candidate, or returns `None` only when none matches; opening and validation
failures raise without skipping to another candidate. Enumeration order is
unstable, so callers should select explicitly when device choice matters.
Other host APIs and the CLI retain their single-candidate default.
The path is a selector, not authentication. Adapter status uses only reports
`0x01` and `0x02`; channel INFO is separate.

Python exposes operations through one `Adapter`: decoded device and
channel information, adapter reset, a channel `send` interface, I²C
read/write/write-read and SPI operations. `send` returns immutable read bytes
on success; a valid non-success peer response raises `DeviceError`, retaining
its status, confirmed/unknown write progress and partial read data. Transport
failures remain exceptions, and sequences are allocated internally.
It accepts transfer/exchange commands and validated protocol target fields,
not unchecked clock/configuration/reset submission. Clock/settings arguments
express expectations; configuration and authorized reset remain explicit.
It is a concrete hardware object, not an abstract handle plus a HID subclass.
Device Identity belongs to it directly; its name derives from reported metadata.
Raw reports and channel objects are implementation details. INFO is fresh and
includes named peer statistics; private channel engines are reused without
duplicating backend request state. SMBus/SpiDev wrappers call this handle and
do not close its engines when the adapter was supplied by the caller.
SPI board/select safety is explicitly bound before transfers and cannot be
replaced within the handle. The OHBP package also owns adapter acquisition,
backend binding and authorized reset submission in private modules,
without a separate adapter package. These implement the logical AdapterControl
responsibility. Python consumers import acquisition helpers, `Adapter` and
supported model/interface types from `openhidbus.ohbp`, never its implementation
modules or private engines. SMBus/SpiDev use public INFO and adapter operations,
including explicit uncertainty fencing without reset or replay. Backend/framing
plumbing and white-box tests may use internal wire helpers.
Wire codecs remain independent of I/O and board policy.
Python uses two private wire-codec modules: `_frame` for HID framing and
`_stream` for message headers and I²C/SPI commands/responses. Wire-command
constructors are not public API. The bytes interface reuses existing typed
execution; receipt-aware conveniences remain available where wrappers need
metadata captured during the operation, such as SpiDev's committed clock.
Python's internal `_adapter` module is a pure adapter Feature codec and reset
model module, not another hardware owner. I²C/SPI transactions use one typed
command path over the shared channel context; there is no parallel raw-stream
execution layer. Compatibility-channel interfaces describe only injected
SMBus/SpiDev operations, while native controls remain on `Adapter`.
The Python implementation consolidates connection lifecycle, bounded native
waits and channel request management in private
[`ohbp/_transport.py`](../../host/python/src/openhidbus/ohbp/_transport.py); the former
top-level backend, channel and native-I/O modules are removed. This preserves
the logical transport responsibilities and safeguards described here rather
than deleting them. Application clients continue to use `openhidbus.ohbp`.
Python's acquisition factory reuses one live adapter per hardware selector
within the process. Per-device creation locks prevent duplicate opens; other
devices can open independently. Repeated default acquisition reuses the first
default-selected adapter. Closed objects are reopened, but a live failed or
reset-fenced object is not automatically replaced. Cache reuse does not prove
connectivity, physical safety or exclusive access by other processes.
Wrappers borrow adapters and do not close shared hardware; explicit adapter
close/context exit affects all borrowers. No reference counts are involved.
Reset re-identification and restart confirmation are explicit caller workflows,
not an embedded recovery supervisor.

Each binding validates INFO at its documented admission points and at
protocol-required checkpoints. Python reads fresh INFO for every transaction
and requires Ready; this does not replace stream correlation. Read INFO before a settings
command and after each successful clock or SPI configuration command. A failed
post-check blocks the next channel request but does not undo the command.
Read INFO before further work after `BUS_TIMEOUT` or `BUS_ERROR`. Channel
Output also requires valid `Ready` status.

An open handle does not prove exclusive ownership or clean traffic. Only one
owner may use the physical interface at a time. The target does not support
cross-process handover; see [reuse requirements](#errors-and-recovery).

## Normal operation and recovery guidance

Validate each request against current INFO and advertised capabilities before
Output. Return peer and backend errors normally; never retry a potentially
executed operation. INFO timing is described under
[opening and ownership](#opening-and-ownership); failure and reuse rules are
below and in the [host reference](../reference/openhidbus-host.md).

## Errors and recovery

Return valid peer statuses and reliable partial progress. A missing, invalid
or uncertain response means completion is unknown: never retry or attribute
late Input to a later operation. Fence the affected channel until the caller
chooses a permitted recovery and a clean traffic boundary is established.
Unrelated channels may continue only if the shared path and their correlation
remain usable. See the host reference for [failure](../reference/openhidbus-host.md#handling-failures)
and [session-change](../reference/openhidbus-host.md#detecting-a-session-change)
rules.

A clean boundary has two independent parts:

- **Ownership:** one caller/deployment owner excludes other handles and
  processes. A device path or successful open does not establish this.
- **Host traffic:** the backend proves prior Output cannot still arrive and
  prior buffered Input cannot be delivered to a new request. The proof follows
  documented backend/OS semantics for the actual handle; a caller assertion
  about ownership does not prove host queue state.

For initial use after an unknown owner, require both parts. For same-session
reuse, retain the boundary across all prior submissions. Before a replacement
handle is used, stop the old reader and prove old I/O is excluded. Empty reads,
quiet time, cancellation, close, timeout, reset and session IDs are not proof
by themselves. Then validate Device Identity, `Ready` and matching channel
INFO, restore required clocks/settings, and re-establish external-select
safety. If a backend cannot prove its part, it must refuse channel Output.

System Reset is explicit and caller-directed; recovery is never automatic.
Before requesting it, the caller must own the adapter exclusively, account for
active or uncertain work and establish board safety. External SPI selects must
be inactive and disarmed, with no pending reassertion, through reset. A trusted
declaration that no external selects exist is sufficient; uncertainty means
do not reset. Reset interrupts bus activity but does not undo operations or
reset peripherals.

Within one AdapterControl owner, reset fails before writing if a channel call,
status read or other reset is active. Once admitted, it blocks new calls;
only its preflight and return-confirmation reads proceed. The local gate cannot
exclude other handles or processes. Write Reboot once, retire the old Backend
and confirm completion only after a bounded return, re-identification and
fresh `Ready`. Never repeat an accepted-but-unconfirmed or uncertain write.
Apply the clean-reuse checks above before using a new handle.

![An explicit System Reset closes operation admission, writes report 0x02 once, waits for re-identification and Ready, and never reuses the old Backend handle or retries an uncertain write.](../diagrams/host-system-reset.svg)

### Close and interruption

Closing blocks new calls and coordinates with admitted operations before
releasing the Backend. Do not hold an adapter-state lock while waiting for an
operation or reader shutdown. Cancellation does not roll back submitted I/O.

## Logical host APIs

Language bindings expose their established I²C/SPI operation shapes as
described in the [API profiles](../../host/api-profiles.md). A binding may
provide the normal adapter-selection mechanism required to open its backend;
it may also expose the narrow per-channel configuration controls described
there. Do not add unrelated connection-management or recovery features.

### Adapter control and information

AdapterControl discovers the adapter and reports only Device Identity (`0x01`)
and System Reset status (`0x02`). It exposes one explicit System Reset action;
its safety, serialization, confirmation and reuse rules are in
[Errors and recovery](#errors-and-recovery). Feature transfers are separate
from channel interrupt traffic and do not use channel response slots.

<a id="i2c-channel"></a>

### I²C channel

Expose the supported I²C operations through the selected language's familiar
API. Validate the address, requested transfer shape, current channel limits
and any required clock before Output. Provide a per-channel `set_clock(rate_hz)`
control for callers who need to select the channel rate outside the
compatibility facade. It does not reserve the rate for a later transfer; use
the transfer's per-call rate as an expectation checked under its channel gate.
The Python binding rejects a mismatch instead of implicitly changing the rate.
See the
[protocol's I²C contract](../reference/openhidbus-protocol.md#i²c) and the
[host channel-preparation guidance](../reference/openhidbus-host.md#preparing-a-channel).

### SPI channel

Expose the supported SPI operations through the selected language's familiar
API. Validate mode, word width, clock, select and transfer shape against the
current channel capabilities. Provide per-channel `set_clock(ceiling_hz)` and
`set_config(settings)` controls for protocol settings not covered by the
compatibility facade. `set_config` supplies the complete SPI channel
configuration because the protocol replaces it atomically. Configuration does
not reserve settings for a later exchange; per-operation settings can assert
the expected configuration under the channel gate. Python rejects mismatches
without reconfiguration. Its speed argument constrains the current clock;
it does not select the highest realizable rate for a new ceiling. That selection
belongs to the explicit clock setter, not a cached preparation decision.
Explicit setters still send
and confirm their command. One API call must preserve the
protocol's exchange and select boundaries; reject unsupported multi-segment or
held-select semantics rather than approximating them. See the
[protocol's SPI contract](../reference/openhidbus-protocol.md#spi) and the
[host SPI guidance](../reference/openhidbus-host.md#spi-configuration).

A native SPI handle may provide a caller-supplied external-select safety
coordinator when the binding supports that mode. Compatibility facades remain
automatic-select only; bindings without coordination must reject unsupported
external-select operation before Output.

### Channel reset and restrictions

Native channel handles may expose an explicit caller-directed Channel Reset.
Never reset automatically. A reset does not resolve an earlier operation's
unknown outcome or clear stale host traffic; apply the clean-boundary rules
before reuse. Compatibility facades do not add reset methods.

## Host command-line tools

A CLI uses the same host API and does not implement a second protocol stack.
See the [command-line profile](../../host/cli-profile.md) for command shape;
the CLI must not bypass channel serialization or automate recovery.

## Verification requirements

The scenarios below are target checks, not implementation evidence. Validate
each claimed Backend and report hardware-specific results separately.

### Backend admission and verification

The Backend must preserve report boundaries, serialize Output in order without
duplicate submissions, and provide one reader or equivalent routing. It must
order Input observation with actual Output initiation for every request. Each
write needs a terminal result that cannot later be contradicted. Keep an early
response provisional until END delivery is resolved. A backend may reject a
multi-report request before sequence allocation or Output if it cannot prove
ordered, exactly-once fragment delivery.

On handle retirement, the backend must stop its reader, exclude buffered Input
and account for submitted Output until no old frame can arrive. A new USB
session ends adapter-side work but does not clear host-side queues. If these
backend/OS guarantees are unavailable, refuse channel Output or keep the
channel fenced. Follow the host reference for detailed [delivery and queue
rules](../reference/openhidbus-host.md#sending-requests); verify deadlines,
suspend and reconnect for each claimed platform.

## Design verification scenarios

| Area | Check |
| --- | --- |
| Same-channel calls | Start concurrent bus and configuration calls on one channel; verify each call's INFO checks and Output remain indivisible. A standalone setter followed by a separate transfer is not one atomic operation. |
| Shared channel context | Create multiple facades for the same Backend/channel; verify they share one mutex, sequence allocator, active slot and fence. |
| Independent channels | Hold one channel's response; verify a different channel can submit and receive its own correlated response. |
| Normal channel state | Verify operations validate current INFO and limits at their binding's documented checkpoints. Python reads fresh INFO and requires Ready for every transaction; no INFO read substitutes for transport synchronization. |
| Per-operation settings | Verify captured expectations are checked under the transfer's channel gate. Python rejects mismatches without clock/configuration Output. Bindings with composite preparation keep it under that gate; standalone setters do not reserve values. |
| Shared Input | Interleave responses for different channels; verify the reader dispatches by report ID and each channel validates its active request correlation. |
| Sequence state | Verify nonzero `seq` values differ from the active context's last sent value, including after `DUPLICATE`; do not persist or transfer it. If the context is lost, block Output until a new protocol session and a clean host-traffic boundary are established. |
| Initial open and owner change | Begin with unknown earlier ownership; verify Output remains blocked until exclusive ownership and backend-guaranteed host-queue isolation are established. If the active protocol session's sequence state is unknown, require a new protocol session before Output. |
| Shared Output | Submit concurrent calls; verify report writes and each request's fragments are ordered and delivered at most once. |
| Input queue and loss | Exercise full, unknown-capacity and reported-overflow cases; fence every channel whose response may have been lost. |
| Suspend and deadlines | Exercise suspend/resume and blocked native calls; preserve the response budget and total-wait limit without treating backend timeout as delivery proof. |
| Ambiguous delivery | Inject early Input between request fragments, nonterminal write timeout, late Input and no-slot Input; verify early Input prevents every not-yet-handed-off fragment, especially END, provisional results are not committed, unmatched frames are not reassigned, and uncertain channels remain fenced. |
| Clean reuse | Retire/reopen a handle with queued Output and buffered Input. Request cancellation, then deliver a late frame from the fake backend; verify cancellation alone never authorizes reuse, and only proven exclusion plus identity/Ready/INFO checks releases the fence. |
| Adapter control | Verify discovery/status uses reports `0x01` and `0x02` only; reset fails without writing while a channel operation or reset attempt is active, otherwise writes once and confirms completion only after re-identification and `Ready`. An uncertain write is never repeated and the old Backend handle is not reused. |
| Transport failure | Lose or invalidate one response; verify no automatic retry and no new transaction on the affected channel. Confirm unaffected channels continue only while correlation remains valid. |
| Close race | Race close with operations on multiple channels; verify no new work is admitted after close begins and no backend handle is released while in use. |
