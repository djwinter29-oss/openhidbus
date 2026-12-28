# Shared host architecture

This is an informative design for Python, .NET and Rust host libraries. They
can share responsibilities and observable behavior without sharing source code,
package names, or concurrency primitives. The
[protocol reference](../reference/openhidbus-protocol.md) defines the wire
contract; the [host reference](../reference/openhidbus-host.md) gives
implementation guidance.

This is a target architecture, not a claim that every language implements it or
that any backend has passed v1 or hardware conformance tests.

## Contents

- [Layers](#layers)
- [Host session and channel lifetime](#host-session-and-channel-lifetime)
- [Logical host APIs](#logical-host-apis)
- [Request and response flow](#request-and-response-flow)
- [Errors and recovery](#errors-and-recovery)
- [Host command-line tools](#host-command-line-tools)
- [Language bindings and evidence](#language-bindings-and-evidence)
- [Proposed language API mapping](#proposed-language-api-mapping)

## Layers

![Host layers connect applications through language APIs to adapter information, I2C and SPI channels, a shared host session and an existing HID library. The session handles request tracking and framing, and uses the HID library for channel data and Feature reports. A thin wrapper is optional. Pure codecs support these components. The OpenHIDBus adapter is the physical hardware.](../diagrams/host-architecture.svg)

| Layer | Responsibility |
| --- | --- |
| Application and CLI | Select the adapter and operation; present results. A CLI calls the library rather than implementing wire or bus behavior. |
| Language API | Expose idiomatic resource lifetime, operations and errors. Optional compatibility facades translate supported existing APIs without changing transaction semantics. |
| Adapter information | Expose validated Device Identity, System Reset status and I2C/SPI channel INFO snapshots through the shared host session. |
| I2C and SPI channels | Validate addresses, settings, capabilities and limits; prepare clocks and SPI settings; encode bus-specific commands and interpret results. |
| Host session | Manage the host-side connection to one OpenHIDBus interface. Discover and validate identity and channel INFO, coordinate interface ownership and track session changes. Serialize each channel, allocate sequences, frame and reassemble messages, route Input by channel, correlate responses and apply deadlines. |
| Codecs | Encode and validate reports, frames and command messages using explicit limits. Keep them independent of USB, OS handles, CLI and application policy. |
| HID library integration | Use an existing HID library to enumerate and open interfaces and transfer Feature and interrupt reports. Where needed, use a thin wrapper to normalize report-ID conventions and surface available I/O, disconnect and queue errors. It does not decide bus semantics or recovery policy. |

These are logical boundaries, not a required directory layout. Feature reads
use the HID library through the session; channel commands use the tracked data
stream. The term *backend* below means the selected HID library and any thin
integration wrapper, not a new HID driver. Each language can select an existing
library that supports the required operations; platform behavior must be
verified separately. Bus-specific codecs may live with their channel modules
provided they remain independent of HID and application code. For Python's
current module layout, see the [Python project](../../host/python/README.md).

The OpenHIDBus adapter is the physical USB hardware; the host session is its
host-side connection. Adapter information is a read-only interface alongside
the bus channels, not a new protocol channel. It uses the same host session
and validated state as the channel interfaces. Individual Feature reports are
snapshots taken at different times; an aggregate status view is not an atomic
snapshot of the whole adapter. Surface failed reads and do not present old data
as a fresh result. Information reads do not issue bus transactions or reset
the adapter.

## Host session and channel lifetime

![The host session sends Feature reads separately from channel Output. A shared Input reader identifies the channel and checks for an outstanding request before per-channel reassembly and response validation.](../diagrams/host-session.svg)

The diagram shows logical responsibilities and paths, not required modules.
Feature reads use the control path; channel Output and Input use interrupt
reports. The [host reference](../reference/openhidbus-host.md) describes the
detailed transport, concurrency and recovery rules.

- **Session connection** manages discovery, identity, interface ownership and
  lifetime. Feature reads validate identity, reset status and channel INFO
  without using the channel stream.
- **Per-channel state** owns the operation gate, sequence, outstanding request,
  response reassembly, confirmed settings and pending INFO checks. Register the
  request before sending Output; normally at most one request is outstanding
  on a channel. Independently tracked channels can progress concurrently
  subject to backend capacity; do not hold a session-wide state lock while
  waiting for one channel's response.
- **Input dispatch** uses a shared reader to identify the channel and check
  its outstanding request before buffering fragments. The channel then
  reassembles and validates the response, including sequence, command and
  target, before delivering the result. Follow the
  [failure rules](../reference/openhidbus-host.md#handling-failures) for late
  Input on a failed channel.
- **Shared session behavior** applies deadlines and handles failures. Notify
  each affected caller, preserve unknown completion and reliable progress, and
  attempt required INFO reads. The caller decides whether to continue or
  recover; there is no automatic replay or reset.

A backend I/O timeout ends one call, not necessarily the request. Keep the
adapter preparation limit, host response deadline, total wait limit and
backend I/O deadline distinct as described in
[sending requests](../reference/openhidbus-host.md#sending-requests). A
backend that cannot bound a native call must expose that limitation; the host
must not claim that its response deadline can interrupt that call.

### Opening and handover

1. Enumerate candidates without bus activity. Validate Device Identity and
   derive channel report IDs from its validated counts. Read and validate
   channel INFO and System Reset status in the
   [discovery order](../reference/openhidbus-protocol.md#discovery).
   Reject unsupported versions and ambiguous selections.
2. Coordinate exclusive **interface** ownership before writing. One host
   session owns the interface and its Input reader; channel handles select a
   bus family and channel number within it. They share that session rather than
   independently reading Input. OS-enforced exclusivity or external caller
   coordination can provide ownership. A backend must report when it cannot
   enforce exclusivity; it must not claim that a process-local lock excludes
   other programs. A broker is optional, not required for direct access.
3. Keep identity and fixed capabilities per session, and live state, clock,
   SPI settings, request sequence and pending checks per channel. Validate
   changes against fresh INFO where the protocol requires it.
4. On a detected session change or disconnect, stop use of the old session,
   report unresolved operations that may have reached the adapter as completion
   unknown, and rediscover before further writes. Closing a channel releases
   that handle, not other channels. Closing the host session invalidates its
   channel handles and prevents new requests.

Discovery and INFO do not prove earlier traffic is absent or that a ready
channel is idle. Reset is not a prerequisite imposed by this architecture.
The caller may explicitly request one subject to the protocol's reset and
ownership rules.

For example, one open host session can expose adapter information, I2C channel
0 and SPI channel 1. The channels use report IDs derived from that adapter's
validated identity. Closing either channel does not close the shared interface
while the other still uses it.

An open selects one candidate explicitly and revalidates it; discovery does
not reserve the interface or prove that it is still the same session. The
caller either acquires OS-enforced interface exclusivity or declares that it
has coordinated exclusive access externally. Report if the backend cannot
enforce exclusivity. An external declaration is the caller's responsibility,
not proof that other programs are excluded.

For a verified handover, `prepare_handover(channels)` first establishes an
interface-wide admission barrier. Calls racing the barrier are either admitted
and tracked before it, or rejected with a handover-in-progress error. No new
channel operation or INFO read is admitted while handover is in progress.
Already admitted calls, their required INFO checks and Input dispatch continue
under their normal deadlines; they are not cancelled, replayed or replaced.
Use a bounded handover wait and expose any backend call that cannot be bounded.

After admitted calls have resolved, capture the history and freeze further
Output and INFO reads atomically with respect to admissions and state commits.
On success the session remains frozen until closed and returns the trusted
history described in
[sharing and handover](../reference/openhidbus-host.md#sharing-and-handover).
It includes session identity, sequence and clock history, session-long
restrictions, and any pending INFO checks and their expected values for the
selected channels. The handover fails rather than claiming verified history
if any earlier request is unanswered or still queued, or earlier Input cannot
be excluded, or an external select coordinated by the session may still be
asserted or rearmed by a pending coordinator action. It also fails for a
selected channel with a transport failure or missing required history. On
failure, release the admission barrier and report
the cause unless the session is closing or invalid; never reopen such a
session. Any still-running calls remain tracked and their channel gates remain
in force. A session change or close racing the capture prevents a successful
handover. The caller coordinates transfer of interface ownership and the
history to the next owner without an intervening writer.
The new owner validates the identity and fresh INFO and checks the history
before using the channel. The API does not prescribe how the history is
transferred or establish that a declaration is trustworthy.

Without verified history, opening and read-only information access do not
establish a clean stream. The caller must explicitly choose whether to
proceed under the uncertainty described in the host reference, leave the
channel unused, or establish a new session and exclude old traffic. Neither
open nor handover automatically resets the adapter or replays work.

## Logical host APIs

The following language-neutral signatures describe the proposed shared
capabilities, not implemented method names or a wire change. Language bindings
may use idiomatic names, resource management and error types. All handles use
the same host session and validated per-channel state.

### Session and adapter information

```text
discover()                                    -> AdapterCandidates
open(candidate, ownership, history)           -> HostSession
session.prepare_handover(channels)            -> HandoverState
session.information()                         -> AdapterInformation
session.i2c(channel)                          -> I2cChannel
session.spi(channel, board_polarity_mask)     -> SpiChannel
session.close()

information.identity()                        -> DeviceIdentity
information.read_system_status()              -> SystemStatus
information.read_i2c_info(channel)             -> I2cInfo
information.read_spi_info(channel)             -> SpiInfo
```

`ownership` identifies OS-enforced exclusivity or caller-coordinated
exclusivity. `history` supplies verified handover evidence or identifies an
unverified history; it does not itself prove a clean stream. The precise
language-specific representations and transfer mechanism are not prescribed.
`prepare_handover` temporarily blocks new channel operations and INFO reads
during the attempt and remains frozen only on success; close the old session
and transfer ownership under the caller's coordination before the new owner
writes.

`identity()` returns the validated identity for the open session, including
the session ID and channel counts. `read_system_status()` reads Ready or
Rebooting. Each channel INFO call reads and validates a fresh report, exposing
its session ID, state, clock, capabilities and applicable settings and
counters. Failed reads are errors, not stale snapshots presented as fresh.
These reads do not perform bus transactions or request resets. Individual
snapshots are not an atomic adapter-wide snapshot or evidence of an idle
stream.

Order INFO reads and state commits per channel. A read that was submitted
before a command response and completes afterwards is an observation of an
overlapping interval, not a post-command check: it must not overwrite state
confirmed by that response or a later check. Its caller may receive the
validated snapshot, but it does not establish current state. Order overlapping
reads so that an older observation cannot overwrite a newer committed one.
Any post-command check uses an INFO read submitted after the validated command
response, checks the expected session and command-specific values, and
remains associated with that command. An older or different-session snapshot
cannot satisfy it. Detecting a session change still invalidates the old
session. If relative observation order cannot be established, do not install
the ambiguous snapshot as confirmed state. Implementations may serialize reads
or use equivalent ordering; neither approach may block the shared Input reader
while waiting for a channel response. These rules do not make a snapshot proof
of idleness or stream synchronization.

The channel number is checked against validated Device Identity. SPI channel
selection takes the trusted board-wide polarity mask, supplied directly or
resolved from a board configuration. Handles for that channel must agree on
the mask. Closing a channel handle leaves other handles usable; closing the
session invalidates them.

### I2C channel

```text
i2c.read_info()                               -> I2cInfo
i2c.set_clock(rate_hz)                        -> ControlResult
i2c.transfer(address, write_data, read_length, rate_hz) -> BusResult
i2c.read_counted(address, write_data, rate_hz) -> BusResult
i2c.probe_write(address, rate_hz)             -> BusResult
i2c.probe_read(address, rate_hz)              -> BusResult
i2c.reset()                                   -> ControlResult
i2c.close()
```

An address specifies seven- or ten-bit addressing and a target value. Validate
the address and advertised addressing mode before submission. `write_data` is
a byte sequence and `read_length` is a nonnegative byte count. `transfer`
performs one write, read or combined write-read transaction;
both lengths zero are rejected rather than silently becoming a probe.
`read_counted` performs the optional count-prefixed form in one transaction
and returns the Count byte and reliable data prefix. A preceding write also
requires combined-transfer support; the
[protocol](../reference/openhidbus-protocol.md#count-prefixed-read) defines
the Count and capability limits. `probe_write` and
`probe_read` explicitly request their respective address probes, subject to
advertised capabilities; a read-direction probe accepts only seven-bit
addresses. An address NACK is distinguishable from a transport failure and
from other bus statuses. `set_clock` requests the exact rate in Hz.

Every bus operation supplies its intended `rate_hz`; a binding may instead
capture an immutable rate from a configured handle when the call is admitted.
Validate the complete operation and rate before preparation. Hold the channel
gate while checking clock history, setting the exact rate if needed, checking
INFO after a successful clock command and performing the dependent operation.
Do not let another handle change the clock between preparation and the bus
operation. If preparation fails, send no bus operation and preserve any clock
command result and INFO-check failure. A standalone `set_clock` changes the
shared channel but does not reserve that rate for a later operation. Apply the
[clock initialization rules](#i²c-api) to transfers, counted reads and probes.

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
    configuration: SpiConfiguration, clock_ceiling_hz,
    chip_select, mode, bit_order, select_active_high, duplex,
    write_data, read_length, fill
```

`configuration` supplies the complete SPI settings, including the trusted
board-wide polarity mask, automatic-select and three-wire settings, and
delays. A change replaces the complete configuration and is checked against
capabilities and fresh INFO. Before sending any `SET_CONFIG`, including a
direct `set_config` call, reject a supplied mask that differs from the trusted
channel mask. If the trusted mask is unknown, reject the configuration rather
than guessing it. A polarity change can itself be observed as selection by a
peripheral, even without an exchange. Unsupported fields use the request values
defined by the [protocol](../reference/openhidbus-protocol.md#spi-configuration);
an INFO sentinel is not necessarily a valid request value. `set_clock`
requests a ceiling and exposes the committed rate.

An exchange request supplies the complete desired channel configuration and
clock ceiling as well as the select, mode 0–3, MSB- or LSB-first bit order,
expected select polarity, full- or half-duplex mode, write bytes, nonnegative
read length and fill byte. The fill is an unsigned byte; both write and read
lengths cannot be zero. A binding may instead capture equivalent immutable
settings from a per-device handle at admission. It must not infer the caller's
intent from the last configuration committed by another handle.

Validate the complete request before preparation. Hold the channel operation
gate while comparing its desired configuration and clock with confirmed state,
applying and verifying any required changes, and performing the exchange. No
other handle may alter them between preparation and exchange. Normalize
unsupported fields as described by the protocol when comparing request values
with INFO. If preparation fails, send no exchange and preserve any control
command result and INFO-check failure. A standalone `set_config` changes the
shared channel; it does not reserve those settings for a later exchange.
One call is one exchange and, when automatic select is enabled, one select
interval. Full-duplex write and read lengths need not be equal. Reject
unsupported modes, settings and lengths before bus work.

With automatic select disabled, an exchange also requires an external-select
coordinator supplied by the caller or backend. The logical coordinator contract
is:

```text
coordinator.prepare_exchange(request) -> selection and first-edge assurance
coordinator.finish_exchange(request, outcome) -> success or error
coordinator.notify(event)             -> success or error
outcome = not_executed(error) | peer_result(BusResult) | completion_unknown(error)
```

After channel preparation and before exchange Output, `prepare_exchange`
confirms that other external selects sharing the bus are inactive and that the
intended select will be active throughout the exchange's data clocks. It either
asserts and confirms the intended select before returning, or guarantees that
external hardware will select it before the first data edge. The assurance
also identifies one of: the peripheral tolerates an alignment edge; SCK matches
the requested CPOL and remains there until data starts; or external hardware
keeps the peripheral deselected through alignment and selects it before the
first data edge. The latter two support a clean-first-edge peripheral.
Selecting only after the response is too late. Unknown selection, peripheral
requirements or unavailable assurances reject the exchange before Output.
INFO, a previous mode or clock command, and a dummy exchange do not establish
this assurance. The caller is responsible for the board and peripheral facts
supplied to its coordinator.

The channel retains exclusive operation ownership from preparation through
`finish_exchange`. After a validated exchange response, call
`finish_exchange` with that result and wait for confirmation that the external
select is inactive and its trigger is disarmed before returning and allowing
another exchange through any handle, including one using automatic select.
Disarmed means earlier clocks, delayed Output and pending coordinator actions
cannot reassert the select without a new, authorized preparation. If
preparation fails after it may have asserted or armed select or scheduled a
selection action, or the exchange ends without a valid response, also ask
the coordinator to finish and report any failure. A transport failure
still means completion unknown: deselection does not prove that earlier
adapter work has stopped or synchronize the stream.

If finishing fails or disarming and deselection cannot be confirmed, surface
that failure alongside the original preparation error, bus result or
unknown-completion error. Prohibit further exchanges and SPI configuration
changes on the channel until the external owner confirms select is inactive,
the trigger is disarmed, pending coordinator actions cannot rearm it, and the
applicable recovery rules are satisfied. `not_executed` describes the OHBP
exchange; it does not claim that preparation had no physical effect. A binding's structured
cleanup error carries both the original `outcome` and the cleanup error. Never
replace a valid bus result with an unknown outcome solely because external
cleanup failed. The adapter response arrives after its own exchange, so this
host-side completion notification does not guarantee prompt deselection or any
peripheral-specific maximum select duration. Use external hardware if that
duration cannot tolerate host and USB latency.

Do not arm or assert an external select for another exchange while earlier
SPI work or host-buffered Output on that channel may still produce clocks.
This includes an unanswered exchange with automatic select enabled: its clocks
could select an external peripheral during a later operation. Require a
verified boundary excluding that work and old Output, such as a new session
plus exclusion of old host-buffered traffic, or equivalent evidence. Keep
the restriction across session changes until that boundary is established.
An inactive, disarmed select, INFO, or caller acceptance of unknown completion
alone does not provide it. Ordinary caller-directed continuation without
external selection remains subject to the protocol's transport-failure rules.

Coordinator calls must not block the shared Input reader or hold a
session-wide state lock. A callback must not call or wait, directly or
indirectly, for operations on its owning session, including another channel,
INFO, close or handover. Reject direct same-session re-entry rather than
waiting; coordinators must also avoid indirect cross-thread dependencies that
the library cannot detect. Work for the same session may be deferred until
after the callback returns, without the callback waiting for it. Bound
coordination waits where possible and expose any unbounded coordinator call.
A timeout does not prove that a coordinator's physical action did not occur.

The coordinator is shared by the channel's handles. Replace or remove it only
after the external owner confirms that its select is inactive, its trigger is
disarmed and pending actions cannot rearm it; serialize registration and
replacement with channel operations. It remains associated with the channel
while that select may be asserted or armed. `notify` identifies an
abort, channel reset or session change. Notify before submitting a
caller-requested channel reset and promptly upon learning of an abort or
session change, so the owner can deselect and recheck; after a session change
it must also wait for settings to be restored. If external select may be
asserted or armed, pre-reset notification succeeds only when the owner
confirms it is inactive and disarmed, with no pending action able to rearm it.
If that notification fails, do not submit the reset. Report any notification
failure and refuse further exchanges and SPI configuration
changes until the external owner confirms these conditions and coordination
is restored. A notification can arrive after an abort cleanup edge; counts do
not account for that edge or prove replay is safe. The coordinator must account
for disconnect or process loss independently. If select may remain asserted
or armed when a session ends, carry that uncertainty into the next session and
do not exchange or change SPI configuration until the owner confirms it is
inactive and disarmed and pending actions cannot rearm it. Reopening does not
deselect or disarm it.
See the [external-select guidance](../reference/openhidbus-host.md#spi-configuration)
for the complete requirements. A binding that cannot provide this
coordination must reject external-select exchanges, not emulate selection.

### Results and shared rules

```text
BusResult:
    status, write_count (known count or unknown), read_count, data
ControlResult:
    status, accepted_values (when applicable), info_check
info_check:
    not_required | verified(snapshot) | failed(error)
```

`BusResult` preserves the adapter status, confirmed write count, read count and
reliable received bytes. `read_count` is the length of `data`; unknown write
progress remains distinct from zero. A non-OK status is not success.
For count-prefixed reads the received bytes include Count. A language binding
may represent a non-OK status as an error, but must retain that status and any
reliable progress. Transport failure or lost response reports completion
unknown rather than a fabricated bus result.

`ControlResult` preserves the adapter status and any accepted values. Before
returning a successful clock, reset or SPI configuration result, attempt the
required fresh INFO check and include either its verified snapshot or its
failure. `not_required` applies only when no check is required. A binding may
instead raise a structured error containing both the successful command result
and check failure. A compatibility facade that performs such a command while
preparing a bus operation must likewise surface both in its error; it may say
that the bus operation was not submitted, but not that no command executed.
A failed check does not change `OK` into a failed command, and a later
successful read does not change the already returned result.

After a failed read while the session remains active, retain the pending check
and its expectations. A later explicit INFO read may complete it, subject to
the protocol's restrictions on requests and bounded read retries; never resend
the successful command. If the session ends before the check completes, return
the known command result with a session-ended check failure; discard the old
session's pending state and do not treat the result as confirmed for a new
session.
Surface a valid INFO discrepancy separately from a read failure. In
particular, an SPI reset setting mismatch bars that channel for the rest of
the session, even if a later read matches. Other command outcomes and
execution errors follow the applicable protocol and host-reference checks.

Channel `read_info()` and the corresponding adapter-information call use the
same session state. Explicit `reset()` requests do not occur automatically.
All methods validate advertised limits and capabilities, preserve transaction
boundaries, and follow the [recovery rules](#errors-and-recovery). Unsupported
operations fail explicitly; no bus operation is silently split or replayed.

## Request and response flow

For a caller-requested operation, the library:

1. Validates the requested operation and advertised limits before submitting
   data. Unsupported combinations fail explicitly without replacing them with
   a different bus operation.
2. Serializes preparation and the operation on that channel. It verifies
   readiness and the requested clock and SPI settings, including the required
   INFO checks after successful control commands. No other caller may change
   that channel's settings between preparation and the dependent operation.
3. Registers the outstanding request before sending frames, then sends one
   complete OHBP request. A shared Input reader or equivalent dispatcher
   routes interleaved channel reports to their independent request trackers.
4. Identifies the Input channel and checks for its outstanding request before
   buffering fragments. It then validates framing, sequence, command, target,
   status, counts and command-specific data before committing the response. It
   retains reliable partial progress and the original peer status in an error.
5. For a successful control command, attempts its required INFO check before
   returning the combined outcome to the caller. Apply any remaining check and
   recovery restrictions before the next request on that channel. Independent
   channels can progress concurrently, subject to backend capacity and
   shared-device constraints.

Only one request is outstanding per channel during normal operation. An
explicit caller-directed operation after a transport failure follows the
protocol's [failure rules](../reference/openhidbus-protocol.md#transport-failures);
it does not establish synchronization.

I2C write-read remains one combined transaction with its repeated START. SPI
exchange and select boundaries remain intact. Do not split, retry, or substitute
operations automatically to fit a backend or a compatibility API.

### SPI channel configuration

Before any SPI exchange, the caller or deployment supplies the trusted
board-wide `cs_polarity_mask` for the channel, including selects connected to
peripherals that are not in use. The source can be explicit channel
configuration or a documented board route. INFO reports the adapter's
committed mask; it does not prove that the mask matches the board wiring.
Refuse the exchange if the trusted mask is unknown. Compare the masks before
exchange. If they differ, configure and verify the trusted mask only when the
adapter supports that change and the channel is eligible; otherwise refuse the
exchange. A caller whose requested select polarity conflicts with the trusted
mask is rejected before bus activity.

All handles for the channel share the same trusted mask. They must not switch
it between peripherals. For example, an active-low select 0 and active-high
select 1 require mask `0x02`, even while only select 0 is being used.

## Errors and recovery

Keep local validation failures, valid adapter error responses, transport
failures and unknown completion distinguishable. Preserve reliable counts and
data, as well as any failure to read status, without hiding the original error.
Do not treat a timeout as proof that an operation did not run.

After a transport failure, attempt the protocol-required INFO read and report
the result or its failure. Before another caller-requested operation, validate
fresh INFO and any known pending post-command checks. INFO and the caller's
decision do not prove the stream is synchronized: an earlier request may still
be busy, and a delayed response may be mistaken for a later one. A new session
plus exclusion of old host-buffered writes and Input gives a stronger boundary;
neither a session change alone nor a channel reset excludes that traffic. If
SPI settings mismatch the pre-reset snapshot after a successful SPI channel
reset, leave that channel unused for the rest of the session, even if a later
INFO matches.

The library does not automatically repeat a channel request, reset or reboot.
Each new reset after `RESOURCE_BUSY` is separately caller-directed and uses a
new sequence; `RESOURCE_BUSY` means that reset did not execute. Bounded
re-reads of INFO are not a replay of the successful command. The caller decides
whether to continue or request recovery, and a reset cannot undo peripheral
effects or determine an earlier outcome.

### Request lifetime and failure scope

| Event | Required outcome |
| --- | --- |
| Rejected locally, before any Output | Report the validation or unsupported-operation error; no bus request was sent. |
| A write stops before END, and the backend proves END was not delivered and no remaining frames can reach the adapter | The request did not execute. A later START can replace its partial message. |
| A non-END write times out, END was not submitted, and the earlier frame may still arrive | Do not resend that frame, send END or replace the partial message until delivery and ordering are resolved or old frames are excluded. Report failure at the applicable limit. |
| END may have arrived or may still arrive | Keep the request tracked until a valid response, transport failure or the applicable deadline. Do not send a replacement merely because a backend call timed out. |
| A valid response arrives | Record the peer status and reliable progress. Perform any required post-command INFO check before the next request. If that check fails, retain the successful response and report the check failure; observe the protocol's restrictions on subsequent requests. |
| A validated control response is followed by session close or disconnect before its required INFO check completes | Preserve the command result and report the session-ended check failure separately. Do not treat the known command outcome as unknown or carry the old check into a new session. |
| A channel-specific transport failure occurs | Report the affected unresolved request as completion unknown, attempt INFO, and notify its waiters. Independently tracked channels may continue. |
| An endpoint halts, an Input report cannot be attributed, or shared-queue loss is reported | Mark all potentially affected outstanding requests completion unknown and notify their waiters. Attempt the applicable INFO reads and report failures; do not infer which requests ran. |
| A session change or disconnect is detected | Stop old-session traffic, preserve validated responses, resolve other affected waiters with unknown completion where execution is possible, and rediscover before further writes. |

Use one completion decision per request even if a response, deadline, write
error or close occurs concurrently. On shared Input overflow, the affected set
includes every channel whose response could have been lost. The
[host reference](../reference/openhidbus-host.md#sending-requests) describes
deadline, queue and suspend handling. A host timeout, status read or successful
later operation does not determine the earlier operation's outcome.

### Close and interruption

The shared architecture does not require a cancellation API or cancellable
native HID calls. Closing a channel handle prevents new calls through that
handle and waits for calls already admitted through it to reach their normal
result or an error. Each original caller receives that outcome; close does not
replace it. Calls racing with close are either admitted and tracked, or
rejected as closed. Other handles and channels remain usable, subject to the
same per-channel gate. A backend with an unbounded native call can make close
unbounded; expose that limitation rather than claiming a deadline can interrupt
it.

When the host session is closed or a caller is interrupted, do not imply that
submitted I/O was rolled back: retain a pending request until it resolves or
its deadline if the session remains open. If the session ends without a
validated response, report unknown completion to the affected caller when
execution was possible. A validated response remains known even if a later
INFO check or external-select cleanup cannot complete; report that separate
failure as well. Session close prevents new calls and invalidates channel
handles. Do not silently release the channel for a replacement while still
awaiting that request's response.
After a transport failure, only caller-directed continuation may proceed under
the uncertainty described above.

## Host command-line tools

**Status: initial Python frontend and direct Linux HIDAPI access are implemented.** The
[Python project](../../host/python/README.md) provides top-level
`i2cget`/`i2cset`/`i2ctransfer` commands, a bounded `i2cdetect`-style address
scan, a `spidev_test`-style subset, and read-only `device info`.
The CLI uses built-in HIDAPI selection, not an external provider factory.
I²C/SPI commands open the HID adapter directly without resetting it. The CLI
does not verify earlier session history. On Linux,
`--reset-usb-on-start` explicitly requests an adapter-wide reset. Other
processes are not coordinated or excluded; callers must manage shared adapter
access. Other commands and full Linux-tool compatibility remain proposals.

### Boundary

The CLI MUST call the corresponding host library for discovery, capability
checks, transactions, response validation and errors. It MUST NOT duplicate
the OHBP codec, HID framing, retry policy or bus transaction implementation.
The reference CLI is Python and MUST use the Python host library.
The current Python syntax and output are documented in the
[Python README](../../host/python/README.md). `device list` and any broader
cross-language interface remain proposed. If language-specific front ends are
later added, command names, arguments, output, exit behavior and safety rules
MUST match.

### Proposed command families

The Python commands below are implemented except for the proposed `device list`.
Examples illustrate their use; broader compatibility remains open.

| Purpose | Example |
| --- | --- |
| List discovered OHBP channels (no peripheral bus probing) | `ohbp device list` |
| Read a register from an explicit I²C target | `ohbp i2cget -y 0 0x50 0x10` |
| Write a register on an explicit I²C target | `ohbp i2cset -y 0 0x50 0x10 0xab` |
| Perform one atomic I²C write-read | `ohbp i2ctransfer -y 0 w1@0x50 0x10 r2` |
| Scan a legal I²C address range with write-direction probes | `ohbp i2cdetect -y 0` |
| Perform one SPI full-duplex exchange | `ohbp spidev_test --channel 0 --cs 0 -s 1000000 -p '\x9f\x00'` |

The Python commands do not accept `--backend`. `--device` selects a HID path
using `path:<hex>`; `spidev_test` also accepts `-D`. The selector may be
omitted only when exactly one OHBP interface is found. The positional `I2CBUS`
value is the OHBP channel number, not a Linux `/dev/i2c-*` bus. Linux-specific
flags and device-node semantics are not implied. `device info` remains
read-only and does not reset the adapter.

Without reset, earlier requests may still execute and earlier responses can be
mistaken for current results, including apparent success. The CLI chooses an
initial sequence randomly but cannot rule out a collision or establish
synchronization. Detected failures are reported without automatic retries. The
user decides whether to reset or retry; an unanswered operation remains unknown.
INFO cannot show whether an earlier request is still busy; a new request can
be dropped, or a delayed response can cause another failure or be mistaken for
the new response.

An explicitly requested USB reset affects every interface on the adapter. It
does not reset attached peripherals or prevent other processes from opening the
HID device; do not use other programs on the adapter concurrently. Configure
read/write access to the selected HID interface and, when requesting USB reset,
its `/dev/bus/usb/BBB/DDD` node. This project ships
no udev rule; use a narrowly scoped, administrator-managed device policy, not
world-writable device nodes. Only scan buses whose attached peripherals are
known to tolerate the selected address probe.

`i2cdetect` scans only seven-bit addresses `0x08` through `0x77` by default.
`--start-address` and `--end-address` narrow that range; reserved addresses
cannot be included. `--probe-mode write` is the default and issues one
write-direction address probe per address. `--probe-mode read` explicitly
selects read-direction probes; a target can hold SDA low after acknowledging
one, blocking the bus. The command never falls back between probe types or
retries. The table appears as the scan progresses, one address at a time.
`--` means no ACK, a hexadecimal cell means ACK, and `??` marks
addresses without a confirmed result when a scan stops on an error; the
interrupted probe may have executed. An ACK does not identify
a device.
Use `ohbp device info` to inspect `probe` and `read_direction_probe`; a scan
requires the corresponding feature. The default RP2350 reference firmware
advertises neither; an opt-in experimental write-probe build is described in
the [firmware README](../../firmware/rp2350/README.md).

The proposed `device list` should display the adapter selector, report ID, bus
type and channel ID for each entry. Display the I²C and SPI channel counts from
the Device Identity report.
`device info` also shows firmware as major.minor.patch (or unavailable),
the separate wire version, limits and applicable select polarities. For
I²C it shows the committed `clock_hz`, supported features, topology,
clock-stretch limit and channel state. For SPI it shows the committed
`clock_hz`, `min_hz` and `max_hz`, supported modes and bit orders, committed
settings and channel state. `-s` / `--speed` sets the SPI ceiling in Hz; the
CLI displays the committed rate.

Do not reset a shared adapter implicitly to recover a failed command. A channel
reset on either family needs exclusive ownership of the entire HID interface
and explicit user intent, for example a `--reset` option. After the reset
returns `OK`, the host library reads INFO and
[checks it](../reference/openhidbus-protocol.md#channel-states) before the next
request. A channel reset cannot flush a
[transport failure](../reference/openhidbus-protocol.md#transport-failures) or
resolve earlier work or responses. The host checks status and
reports the error; the user decides whether to issue another command or reset.
Report a channel that stays inhibited after one further reset; do not loop.

Every bus operation MUST identify its adapter, channel and target or address
range explicitly or through an unambiguous user configuration. Validate
advertised settings and transfer limits before submission. Never silently split
a bus transaction, round a requested speed up, or retry an operation with
uncertain completion. Display received data unambiguously and distinguish
device errors from transport failures and unknown completion.
On an error, report the channel state if its INFO read succeeds, or report a
failed status check without hiding the original error.

### Safe discovery

`device info` and the proposed `device list` discover adapters and channels;
multiple channels may share an adapter. They do not scan I²C addresses or issue
bus probes. `i2cdetect` is a separate, explicit bus scan and issues real
address-probe transactions. Some targets may react to probes or enter an
unexpected state; read-direction probes can leave the bus stuck. Only
ADDRESS_NACK means an address did not respond; other errors stop the scan.

### Implementation and tests

The Python package implements the command parsers, library facades and direct
Linux HIDAPI access. Tests cover command
parsing, fake-library behavior, Linux USB path handling and
protocol codecs; they do not prove exclusion of unrelated HID clients, HIDAPI
deadlines, hardware behavior or full v1 conformance. Hardware checks remain
separate and opt-in. If other language front ends are later added, run the
same CLI contract tests against them.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](../../host/python/README.md) contains a pre-alpha library, direct HID support and fake-backed tests. It is not a drop-in replacement. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](../../host/dotnet/README.md) contains an early codec targeting historical vectors; HID and bus APIs are planned. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](../../host/rust/README.md) is a plan, not a published host implementation. |

Use the same protocol scenarios and independently reviewed v1 vectors for each
implementation, with fake backends for framing, concurrency, error, close and
interruption paths. Separately test each OS/backend combination and hardware
fixture. The [v1 conformance plan](../reference/openhidbus-conformance.md) is
not itself execution evidence; the existing
[historical corpus](../../tests/conformance/README.md) does not establish v1
conformance. Record what was actually tested and do not infer cross-language,
OS or hardware compatibility from another implementation's results.

### Backend capability and evidence

These are current documentation and investigation targets, not v1 pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery and INFO decoding exist; complete report-descriptor validation is not established | External ownership coordination is required; synchronous native calls may be unbounded | Not established for the current direct path |
| Python HIDAPI on Windows or macOS | Direct bus access is unverified | Exclusivity and wait behavior are unverified | Unverified |
| .NET and Rust host backends | Planned; no backend behavior established | Unverified | Unverified |

For each claimed combination, record tests for report ID and length
normalization, interrupt versus Feature I/O, descriptor or OS-parsed
capabilities, exclusivity, native-call deadlines, suspend timing, queue
capacity and loss reporting, and disconnect/reconnect with buffered traffic.
Include the fixture, versions, outcomes and omissions; do not promote a fake
or one OS result to hardware or cross-platform evidence. See the
[Python backend status](../../host/python/README.md#hidapi-backend-status)
and [conformance evidence levels](../../tests/conformance/README.md#evidence-levels).

For the target architecture, missing mandatory report-layout evidence prevents
Output; OS-parsed capabilities may establish it where the raw descriptor is
unavailable. If exclusivity is not enforced, require caller-coordinated
ownership. Follow the [deadline and queue guidance](../reference/openhidbus-host.md#sending-requests)
when suspend timing, native waits or capacity are unavailable; do not promise
losslessness or an interruptible deadline without evidence.

### Design verification scenarios

The following are proposed host-level checks, not a record of executed tests:

| Area | Expected observation |
| --- | --- |
| Selection and lifetime | Select two channels on one adapter; closing either channel leaves the other usable. Closing the host session invalidates both. Ambiguous adapter selection fails. |
| Adapter information | Read identity, reset status and channel INFO through the shared session without a bus transaction or reset. Surface failed reads and distinguish earlier snapshots from fresh results. |
| INFO ordering | Delay a pre-command INFO read until after a control response and its check; it cannot overwrite confirmed settings or satisfy the check. Reverse completion of concurrent reads and reject ambiguous state updates. A different session invalidates the old one. |
| Interface ownership and handover | Simulate a backend without OS exclusivity; expose that limitation and require caller coordination before Output. Race admission and INFO commits with handover: admitted calls resolve, later calls are rejected, and captured history cannot change before freeze. On failure, release the barrier unless the session ended. Reject verified handover with unanswered work, unexcluded traffic, an external select that may remain asserted, or missing history. Unverified continuation requires the caller's decision. |
| Clock initialization | Start a new session in state 3 with startup `clock_hz` equal to the requested I2C rate. Send the clock command and verify INFO before the first transfer. Check the same case after a session change or missing trusted clock history; an inhibited channel does not receive a clock command merely to establish history. |
| I2C rate ownership | Interleave two handles requesting 100 kHz and 400 kHz. For transfers, counted reads and probes, verify that each captures its own rate and holds the gate through clock preparation, INFO and bus work. A standalone clock call does not reserve the rate. Failed preparation sends no bus operation and preserves the clock outcome. |
| SPI polarity | With mixed active-low and active-high peripherals, every handle uses the same board mask. Reject a conflicting direct `set_config` before any configuration Output, including a mismatch on an unused select. A configurable mismatch with INFO requires successful configuration and verification. |
| SPI settings ownership | Interleave handles A and B with different three-wire, delay, automatic-select or clock settings. Each exchange uses its own captured settings; hold the gate from preparation through exchange. If configuration or its INFO check fails, send no exchange and preserve the control result. A standalone configuration call does not reserve the channel. |
| External SPI select | Reject before Output if selection cannot be assured. Cover direct and hardware-coordinated selection and the clean-first-edge rule. On unknown completion, confirm deselection and disarming; simulate delayed clocks and a pending coordinator action that could rearm selection. Block unsafe reuse and verified handover until disarming is confirmed, and block new external selection until old work and Output are excluded. Test the same after an unanswered automatic-select exchange. Preserve the original outcome and cleanup failure. Recheck after abort, reset and session change. |
| Coordinator re-entry | Attempt same-session channel, INFO, close and handover calls from a callback, including two callbacks on different channels. Reject direct re-entry without deadlock; test the coordinator's obligation not to wait on indirect cross-thread dependencies. Deferred work runs only after the callback returns. |
| Input dispatch | Route interleaved reports to their channels. On a nonfailed channel with no outstanding request, reject unsolicited Input before buffering; handle late Input on a failed channel according to the host reference. |
| Shared and local failures | A channel-local response error notifies its waiter without failing an independent request. An unattributable report or proven shared-queue loss notifies every affected waiter with unknown completion. |
| Request lifetime | Race operation admission, response, timeout, channel close and session close. Reject calls not admitted before close, deliver each admitted call's outcome once, retain known progress, and never replace a request while still awaiting its response. Inject uncertain non-END and END writes; do not resend uncertain frames or continue without delivery and ordering evidence. Closing one handle leaves other handles usable. |
| Recovery | After transport failure, attempt INFO and require caller direction; do not infer idle or synchronization, replay I/O, or reset automatically. After reset `RESOURCE_BUSY`, send no second reset until separately requested; a new attempt uses a new sequence. |
| API mapping | Exercise explicit channel selection, I2C frequency, optional counted reads and probes, and unequal-length SPI full duplex. Reject missing or conflicting route rates, SPI masks, ownership or history choices before Output. Reject unsupported operations before bus work without changing transaction boundaries. Against the pinned SPI profile, reject `xfer` and over-limit `xfer3` without bus activity; test single-interval `xfer2` and in-limit `xfer3`. Test pinned upstream APIs and label OpenHIDBus extensions separately. |
| API results | Preserve peer status, reliable partial progress and unknown completion. Return a successful control result with its failed INFO check; retain the pending check without resending the command. Close or disconnect after validated control `OK` but before INFO: preserve `OK`, report the ended check and discard old-session pending state. Test a later successful read in a still-active session, valid settings discrepancies and the session-long SPI reset restriction. |

Additional proposed variations for this API, not protocol conformance results:

- **Fragment timeouts:** For TR-032 and TR-035, time out a non-END Output
  fragment. Separately establish that it arrived exactly once in order, was
  not delivered with no frame still queued, or may still arrive. Continue only
  in the first case; in the second, abandon the partial message without
  automatic replay. In the third, submit neither the next fragment nor a
  replacement START until delivery and ordering are resolved or old frames are
  excluded. Test delayed delivery after the host limit. With END delivery
  uncertain, wait for a valid response or the deadline, never resend or
  replace it, and preserve unknown completion if no response arrives.
- **Control results:** For LC-101, delay the INFO read after validated `OK`.
  The combined result is not delivered before the check is attempted. Fail
  the read or end the session before completion; retain `OK` and report the
  check failure separately. Do not replay the control command.
- **I²C rates and routes:** Interleave handles requesting 100 kHz and 400 kHz
  for transfers, counted reads and both supported probe directions. Inspect
  the clock and bus trace for each admitted call. Pause between clock `OK`,
  INFO and bus work; another handle cannot change the rate. A standalone clock
  call does not reserve a later transfer's rate. Inject a failed clock response
  and separately a successful response followed by failed INFO: send no
  dependent operation and retain the control outcome and check failure. Omit
  or conflict route rates, SPI masks, ownership or history choices and fail
  before channel Output. Unverified history does not exclude old traffic.
- **SPI settings and selection:** For SP-065 and SP-067, race handles with
  different settings and clocks and verify their captured values. Failed
  configuration or INFO sends no exchange and preserves the control result.
  Test direct and hardware-coordinated selection: the intended select remains
  active throughout data clocks and other external selects remain inactive.
  Unknown or failed assurance sends no exchange. If preparation may have
  asserted select before failing, attempt cleanup and report any failure
  alongside the original outcome.
- **External-select cleanup:** Use a controlled fake or instrumented hardware
  that can remain armed after select becomes inactive. After unknown
  completion, inject delayed Output and clocks; verify cleanup disarms the
  trigger and pending coordinator actions cannot rearm it. If this cannot be
  confirmed, retain the original outcome and cleanup error, block exchanges
  and configuration changes, and reject verified handover. Repeat across
  disconnect and session change. Even after disarming, refuse new external
  selection while earlier work or old Output can still clock the bus, including
  after an unanswered automatic-select exchange. Release that restriction only
  after establishing the [stronger boundary](#spi-channel).
- **Coordinator callbacks:** Attempt same-session calls on both channels,
  INFO, close and handover from callbacks. Direct re-entry fails without
  blocking the shared Input reader; test two concurrent callbacks and deferred
  work. Separately exercise the coordinator's obligation not to wait on
  indirect cross-thread dependencies, which a library cannot generally detect.
- **Reset retry:** After a caller-requested reset returns `RESOURCE_BUSY`
  (RC-033), send no second reset until separately requested; a new attempt uses
  a new sequence. Uncertain completion is not `RESOURCE_BUSY` and is not
  automatically retried.

Use the [transport](../reference/openhidbus-conformance.md#transport),
[request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle),
[SPI](../reference/openhidbus-conformance.md#spi), and
[ownership](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)
scenarios alongside these host API checks. Record actual backend and hardware
evidence separately.

## Proposed language API mapping

The following API profiles are proposals, not claims of implemented drop-in
compatibility. They have not been fully reviewed against the current protocol.
The protocol and host references govern any conflict, including recovery and
wire behavior. MUST in these profiles describes the proposed library contract,
not an additional wire requirement.

### Python compatibility goal

The goal is that an application using the supported `smbus2` and `spidev`
API profiles can run without source changes when its environment selects
the OpenHIDBus compatibility distribution and configures the adapter route.
The distribution will provide the import names `smbus2` and `spidev`.
Applications keep their existing imports and call sites; deployment selects
the HID adapter separately.

This is a bounded compatibility goal, not a claim that every application
using every `smbus2` or `spidev` feature will work unchanged. The support
matrix below describes the proposed profile. Calls outside it MUST fail
explicitly before bus activity; they MUST NOT appear to succeed or silently
change bus semantics. The initial proposed test targets are `smbus2` 0.6.1
and `spidev` 3.8. These version pins are targets, not compatibility evidence:
test the package versions and the supported methods before making a claim.

The existing constructor and open calls remain unchanged. Their integer or
path arguments are **logical selectors**, resolved by an explicit host-side
route configuration to a HID adapter, OHBP bus and, for SPI, chip select.
They do not assert that a Linux bus number or device node exists on the
current OS. For example, the route for `SMBus(1)` may identify one adapter
by its USB serial string and select that adapter's I²C controller.
`open_path` and path-valued `SMBus` selectors resolve through the same
configuration; arbitrary OS device paths are not interpreted as HID paths.
Each configured I²C or SPI selector resolves to one channel of an
adapter. Applications may open independent channels and use them
concurrently; calls sharing one channel remain serialized.

For an I²C selector, the route supplies the requested rate in Hz because
the upstream constructor does not. For SPI, it supplies the trusted
board-wide polarity mask for every advertised select; the application supplies
the speed ceiling through `max_speed_hz` or a per-transfer `speed_hz`. Each
route also identifies the ownership mode and history policy: verified handover,
a new session with old traffic excluded, or explicit acceptance of unverified
history. A declaration of external ownership or unverified history does not
prove exclusivity or stream synchronization. Multiple routes to the same
interface share one session and its channel state; their board-wide masks must
agree. Discovery and INFO remain non-atomic snapshots and do not exclude stale
traffic.

Reject missing, invalid, conflicting or ambiguous required route information
before any channel Output, rather than inventing a frequency, mask, ownership
or history. Validate the selected rate and capabilities before the dependent
operation. The caller or trusted deployment is responsible for ensuring the
rate and board configuration are safe for the actual peripherals.

If a selector is ambiguous, absent or unsupported, opening MUST fail rather
than choosing the first discovered adapter. The route configuration format,
module distribution/package installation, and coexistence or replacement
rules for upstream `smbus2`/`spidev` remain to be designed. The no-source-
change goal applies only when deployment installs the OpenHIDBus shims in
the expected import environment, configures selectors, and uses operations
in the tested support matrix.

### I²C API

All handles on a channel share one session, lock and verified clock
cache, as [channel preparation](../reference/openhidbus-host.md#preparing-a-channel)
requires. Request the frequency in Hz exactly; a frequency outside 1 Hz to
1 MHz fails locally. Each handle supplies its requested rate; the session serializes clock
changes with their dependent transactions. The caller must select rates
suitable for the devices on the bus. Track whether a clock command succeeded
in the current session independently of the numeric cached rate. When the
channel is eligible and the caller has chosen to proceed, set the requested
rate if the channel is in state 3, trusted current-session clock history is
unavailable, or the verified rate differs. This includes state 3 when its
startup `clock_hz` already equals the requested rate. Check INFO after the
command before the transfer. Discard current-session clock evidence after a
session change or loss of trusted history. Do not send a clock command to an
inhibited or resetting channel merely to establish history. Reusing the cache
does not prove that earlier traffic is absent or the channel is idle.

Reject empty reads, writes and empty phases of combined APIs locally rather than
turning them into probes or different transactions. Only an explicit probe
API, such as `write_quick`, may submit two zero lengths, and only when
feature bit 2 is advertised. An ADDRESS_NACK from a probe means no target
acknowledged the address; it is a normal result, not a channel fault.

#### Python: `smbus2`

Module and names: `smbus2.SMBus`, `smbus2.i2c_msg`.
The intended common call signatures and results are:

```python
SMBus(bus=None, force=False)
SMBus.open(bus)
SMBus.close()
SMBus.write_quick(i2c_addr, force=None) -> None
SMBus.read_block_data(i2c_addr, register, force=None) -> list[int]
SMBus.read_byte(i2c_addr, force=None) -> int
SMBus.write_byte(i2c_addr, value, force=None) -> None
SMBus.read_byte_data(i2c_addr, register, force=None) -> int
SMBus.write_byte_data(i2c_addr, register, value, force=None) -> None
SMBus.read_word_data(i2c_addr, register, force=None) -> int
SMBus.write_word_data(i2c_addr, register, value, force=None) -> None
SMBus.read_i2c_block_data(i2c_addr, register, length, force=None) -> list[int]
SMBus.write_i2c_block_data(i2c_addr, register, data, force=None) -> None
SMBus.i2c_rdwr(*i2c_msgs) -> None
i2c_msg.read(address, length)
i2c_msg.write(address, buf)
```

The OpenHIDBus-specific extension
`SMBus.read_quick(i2c_addr, force=None) -> None` requests a read-direction
probe. It is not an upstream `smbus2` method and is not part of the
unchanged-source compatibility claim.

`SMBus` MUST retain context-manager support and normal close behaviour.
`i2c_msg.read` exposes received bytes through the message object as in the
target API. The facade preserves seven-bit addresses and SMBus word
little-endian conventions. `force=None` and `force=False` are accepted for
call compatibility; `force=True` has no OHBP equivalent and MUST fail
explicitly.

| API operation | OHBP behaviour and support |
| --- | --- |
| `write_quick` | One [address probe](../reference/openhidbus-protocol.md) (`w=0`, `r=0`); only when feature bit 2 is advertised, otherwise unsupported without bus access |
| `read_byte`, `write_byte` | One raw one-byte read or write |
| `read_byte_data`, `write_byte_data` | Register byte followed by read, or register plus value write |
| `read_word_data`, `write_word_data` | Register plus two data bytes; SMBus word byte order |
| `read_i2c_block_data`, `write_i2c_block_data` | Register plus fixed-size block; bounded by OHBP capabilities and the target API's length rules |
| `i2c_rdwr` with one write message | One `I2C_TRANSFER` with `r=0` |
| `i2c_rdwr` with one read message | One `I2C_TRANSFER` with `w=0` |
| `i2c_rdwr` with one write then one read to the same address | One atomic `I2C_TRANSFER` with both counts positive and repeated START |
| Other message sequences | Explicit unsupported-operation error; arbitrary multi-message support is out of scope |
| `read_quick` (OpenHIDBus extension) | Explicit read-direction probe (`write_count=0xffff`, `read_count=0`); feature bit 4 required |
| `read_block_data` | One command-byte write followed by a count-prefixed read (`read_count=0xffff`); feature bits 1 and 3 required |

The [v1 transfer specification](../reference/openhidbus-protocol.md#i²c-transfer)
defines optional count-prefixed reads and read-direction probes. The Python
facade maps `read_block_data` to a one-byte command write followed by a
count-prefixed read, and `read_quick` to the explicit read-direction probe.
It checks the corresponding capabilities before submission. The SMBus API
removes the wire Count from successful block results. A Count above 32 can be
a valid protocol result but raises `SMBusBlockLengthError`, preserving Count
and data because the bus operation already succeeded. Arbitrary message
sequences remain out of scope.

SMBus PEC, process calls, block process calls, block writes and host-notify
semantics remain unsupported by the current Python implementation. Their
method names MAY be present for API shape, but calls MUST raise a documented
unsupported-operation exception without touching the bus. A variable-length
SMBus block read MUST NOT be emulated as an arbitrary fixed-length raw I²C
read.

Example application code, unchanged between the upstream imports and the
OpenHIDBus compatibility modules:

```python
from smbus2 import SMBus, i2c_msg

with SMBus(1) as bus:
    bus.write_byte_data(0x50, 0x10, 0xAB)
    value = bus.read_byte_data(0x50, 0x10)
    write = i2c_msg.write(0x50, [0x10])
    read = i2c_msg.read(0x50, 2)
    bus.i2c_rdwr(write, read)
    result = list(read)
```

#### C# / .NET: `System.Device.I2c`

The `I2cDevice` API below is defined by the .NET IoT
[`System.Device.Gpio` package](https://www.nuget.org/packages/System.Device.Gpio)
and documented in the [`I2cDevice` API reference](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice).
OpenHIDBus plans to implement an adapter for that API. The factory
`OpenHidBusI2c.Open(...)` is a proposed OpenHIDBus API, not an existing
`System.Device` method. Preserve the standard synchronous call surface:

```csharp
I2cDevice OpenHidBusI2c.Open(I2cConnectionSettings settings, uint frequencyHz);

void I2cDevice.Read(Span<byte> buffer);
byte I2cDevice.ReadByte();
void I2cDevice.Write(ReadOnlySpan<byte> buffer);
void I2cDevice.WriteByte(byte value);
void I2cDevice.WriteRead(ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer);
void I2cDevice.Dispose();
```

Resolve the settings' logical bus selector through the configured adapter
route to an explicit I²C channel. `I2cConnectionSettings` does not specify a
clock frequency, so the proposed factory takes `frequencyHz` explicitly.
Validate the target address against the advertised address modes and request
that frequency exactly with an I²C clock command. `WriteRead` MUST map
to one atomic OHBP combined transfer. Unsupported selector, address mode,
speed or buffer length MUST raise a documented exception before bus access.
The package may provide async OHBP-specific methods as an extension; the
standard `I2cDevice` surface remains synchronous.

#### Rust: OpenHIDBus-native API

Rust has no standard-library I²C/SPI device API. The primary Rust host API
will therefore be an idiomatic OpenHIDBus API, not a copy of the Python or
.NET surface. It uses typed configuration, mutable device handles for
serialized operations, and `Result` with explicit errors. These names and
signatures are a project proposal, not an existing Rust ecosystem standard.

```rust
pub struct I2cSettings {
    pub address: I2cAddress,
    pub speed_hz: u32,
}

pub enum I2cAddress {
    SevenBit(u8),
    TenBit(u16),
}
```

Proposed method signatures (API sketch):

```text
Adapter::discover() -> Result<Vec<AdapterInfo>, Error>
Adapter::open(adapter: AdapterInfo) -> Result<Adapter, Error>
Adapter::i2c(channel: u8, settings: I2cSettings) -> Result<I2cDevice, Error>
I2cDevice::write(&mut self, data: &[u8]) -> Result<(), Error>
I2cDevice::read(&mut self, data: &mut [u8]) -> Result<(), Error>
I2cDevice::write_read(&mut self, write: &[u8], read: &mut [u8])
    -> Result<(), Error>
```

The application selects an `AdapterInfo` from discovery through its own
configuration or user choice; the library MUST NOT silently choose an
arbitrary interface. Each `AdapterInfo` identifies an adapter's HID interface;
its validated identity describes the available channels. Open the interface
once and select an explicit channel number for each device handle. Handles
share the host session and Input dispatcher, and closing one does not close
the others. Independent channels may run bus operations concurrently. `speed_hz` is
requested exactly with an I²C clock command; a rejected command or mismatched
response is an error, never rounded.
Address variants validate against the advertised address modes. `write_read`
maps to one atomic OHBP combined transfer. Errors MUST distinguish local
invalid configuration, unsupported capability, device-reported bus status,
transport failure and unknown completion. No `no_std` device I/O is implied:
the `no_std` crate owns the protocol codec; this host API requires `std`.

### SPI API

#### Python: `spidev`

Module and name: `spidev.SpiDev`. The intended common surface is:

```python
SpiDev()
SpiDev.open(bus, device)
SpiDev.open_path(path)
SpiDev.close()
SpiDev.xfer(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.xfer2(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.xfer3(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.readbytes(n) -> list[int]
SpiDev.writebytes(values) -> None
SpiDev.writebytes2(values) -> None
```

Supported settings are `mode`, `max_speed_hz`, `bits_per_word`, `lsbfirst`
and `cshigh`. The OHBP mapping supports modes 0-3 when advertised,
eight-bit words, and advertised bit order and chip-select settings.
`cshigh` must match the selected line's trusted board polarity and the verified
channel configuration; it cannot independently reconfigure the line.
`max_speed_hz` maps to the channel's
[clock ceiling](../reference/openhidbus-protocol.md): the facade requests
`max_speed_hz` with a clock command, so the clock never exceeds the request,
and exposes the committed `clock_hz`. A value above `2^32 - 1` is requested
as `2^32 - 1`. Zero or a rejected clock command MUST raise an error; the
facade MUST NOT pick a faster rate. A nonzero per-transfer `speed_hz` is handled
the same way before that exchange. `bits_per_word` other
than 8 and settings such as `no_cs`, `threewire`, `loop`, `read0` and
`mosi_idle_low` MUST fail explicitly.

For a transfer within the adapter's advertised maximum:

* `xfer` is unsupported by this profile and MUST fail before any channel Output.
  Upstream distinguishes its select behavior from `xfer2` between blocks;
  this profile does not assume those boundaries are equivalent.
* `xfer2` and in-limit `xfer3` map to one `SPI_EXCHANGE` and return one
  received integer per transmitted integer, with one chip-select interval.
* `xfer3`, `writebytes2` and any other arbitrary-length helper MUST reject
  data exceeding the advertised maximum before any channel Output. They MUST
  NOT split a logical transaction into multiple selects.
* `readbytes(n)` maps to a read-only exchange with fill byte `00`.
  `writebytes(values)` maps to a write-only exchange.
* Nonzero `delay_usec` is unsupported by this compatibility profile. It MUST
  fail before transfer.

The supported Python and .NET SPI profiles use automatic select, four-wire
mode and zero configured delays. Capture those settings, the trusted polarity
mask and the requested clock with each call; prepare them under the channel
gate. They do not inherit another handle's committed settings.

Example:

```python
import spidev

spi = spidev.SpiDev()
spi.open(0, 0)
spi.mode = 0
spi.max_speed_hz = 1_000_000
received = spi.xfer2([0x9F, 0x00])
spi.close()
```

#### C# / .NET: `System.Device.Spi`

The `SpiDevice` API below is defined by the .NET IoT
[`System.Device.Gpio` package](https://www.nuget.org/packages/System.Device.Gpio)
and documented in the [`SpiDevice` API reference](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice).
OpenHIDBus plans to implement an adapter for that API. The factory
`OpenHidBusSpi.Open(...)` is a proposed OpenHIDBus API, not an existing
`System.Device` method:

```csharp
SpiDevice OpenHidBusSpi.Open(
    SpiConnectionSettings settings, byte boardPolarityMask);

void SpiDevice.Read(Span<byte> buffer);
byte SpiDevice.ReadByte();
void SpiDevice.Write(ReadOnlySpan<byte> data);
void SpiDevice.WriteByte(byte value);
void SpiDevice.TransferFullDuplex(
    ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer);
void SpiDevice.Dispose();
```

Map bus selector, chip-select line, mode, eight-bit data width and frequency
to the configured SPI channel and its advertised capabilities. The proposed
factory receives the trusted board-wide polarity mask; all handles for that
channel must agree on it. It is not inferred from the selected device.
Each call MUST preserve one select interval for the complete transfer.
`Read` maps to a read-only exchange with fill byte `00`, `Write` to a
write-only exchange and `TransferFullDuplex` to a full-duplex one.
Reject unequal read/write buffer lengths, unsupported widths and transfers over the adapter limit before bus
activity. `ClockFrequency` is requested as the channel's clock ceiling in
Hz; a rejected ceiling fails before bus activity, and
the produced rate is exposed through the OpenHIDBus-specific interface.

Discovery details and richer OHBP status/progress belong in additional
OpenHIDBus-specific interfaces, not incompatible changes to `System.Device`
methods. Any optional asynchronous extension follows the same request-lifetime
and unknown-completion rules.

#### Rust: OpenHIDBus-native API

The Rust SPI surface uses typed settings and explicit buffers for each
[direction](../reference/openhidbus-protocol.md).
It is a project API, not an attempt to mirror `spidev` or the .NET method
names:

```rust
pub struct SpiSettings {
    pub chip_select: u8,
    pub speed_hz: u32,
    pub mode: SpiMode,
    pub bit_order: BitOrder,
    pub chip_select_active_high: bool,
}
```

Proposed method signatures (API sketch):

```text
Adapter::spi(channel: u8, board_polarity_mask: u8, settings: SpiSettings)
    -> Result<SpiDevice, Error>
SpiDevice::transfer(&mut self, write: &[u8], read: &mut [u8])
    -> Result<(), Error>
SpiDevice::transfer_in_place(&mut self, data: &mut [u8])
    -> Result<(), Error>
SpiDevice::write(&mut self, data: &[u8]) -> Result<(), Error>
SpiDevice::read(&mut self, fill: u8, read: &mut [u8])
    -> Result<(), Error>
```

`transfer` requires equal buffer lengths and maps to one `SPI_EXCHANGE`;
`transfer_in_place` exchanges each byte in the same buffer. `write` and
`read` map to write-only and read-only exchanges. Each keeps one
select interval for that call. The channel number selects a channel on the
already-open adapter. `board_polarity_mask` supplies its trusted board-wide
mask; handles for the same channel must agree, and the selected polarity in
`SpiSettings` must match it. `speed_hz` is a ceiling written in Hz,
and the committed `clock_hz` is returned in device information. Modes, bit orders, polarity, and
transfer lengths MUST be validated against discovered capabilities before
submission. Unsupported delay or multi-operation sequences return an
explicit error rather than being split or approximated. This device sketch
requests automatic select, four-wire mode and zero configured delays for each
operation; it captures those settings, the board mask and the clock with the
call rather than inheriting another handle's settings.

The Rust crate MAY later provide optional adapters for `embedded-hal` 1.0
traits. Such adapters are not the primary API and MUST reject trait
operations whose transaction boundaries or delays cannot be represented
by the protocol. For `I2c::transaction`, where adjacent
operations of the same kind have no repeated START between them, map:

| Operations | OHBP request |
| --- | --- |
| One or more writes | One write; data concatenated, within `max_write` |
| One or more reads | One read; lengths summed, within `max_read` |
| Writes, then reads | One write-read, if feature bit 1 is advertised |
| Empty operation list, a read followed by a write, or anything else | Unsupported-operation error without bus access |

Reject any zero-length read or write buffer, including one adjacent to a
nonempty operation, before bus access. Do not drop empty operations or turn them
into probes: either can change the trait's START, repeated START or STOP
semantics. The adapter may support such cases only if it can preserve those
semantics exactly; this proposed profile does not.

`i2c_rdwr` messages are separated by repeated STARTs, so they are never
merged; only the sequences listed for `smbus2` are supported.

### Upstream API references

* [`smbus2` 0.6.1 package](https://pypi.org/project/smbus2/0.6.1/)
* [`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html)
* [`smbus2` operations](https://smbus2.readthedocs.io/en/latest/operations.html)
* [py-spidev 3.8 API documentation](https://github.com/doceme/py-spidev/blob/v3.8/README.md)
* [`.NET I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice)
* [`.NET SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice)
* [Rust API Guidelines](https://rust-lang.github.io/api-guidelines/)
* [`embedded-hal` 1.0 API](https://docs.rs/embedded-hal/latest/embedded_hal/) (optional adapter target, not the native API)
