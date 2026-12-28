# OpenHIDBus host implementation reference

This guide provides generic guidance for OHBP host software, independently of
any particular implementation or architecture. The
[protocol reference](openhidbus-protocol.md) defines the requirements for
interoperability.

Numbers marked *unmeasured* are starting points, not test results.

## Contents

- [Opening an adapter](#opening-an-adapter)
- [I2C sentinel transfers](#i2c-sentinel-transfers)
- [Validating Feature reports](#validating-feature-reports)
- [Preparing a channel](#preparing-a-channel)
- [SPI configuration](#spi-configuration)
- [Sending requests](#sending-requests)
- [Reading results](#reading-results)
- [Handling failures](#handling-failures)
- [Detecting a session change](#detecting-a-session-change)
- [Sharing and handover](#sharing-and-handover)
- [Recovery](#recovery)
- [Access and logging](#access-and-logging)

## Opening an adapter

- Follow [Discovery](openhidbus-protocol.md#discovery). The report structure can
  be checked from the raw report descriptor or from the capabilities that the
  operating system has parsed.
- Where USB descriptors are visible, also check the
  [interface and endpoint properties](openhidbus-protocol.md#interface-and-endpoints).
- Use the data report ID to identify a channel. The I²C target address or SPI
  chip select identifies a peripheral on that channel, not the channel itself.
- This guide covers the current protocol. Reject an unsupported protocol version
  during discovery, before reading channel INFO or sending Output.
- Report why a candidate was rejected. A rejected candidate may be an unrelated
  device, so do not reset or reboot it. A known adapter may need an explicitly
  authorized USB reset for recovery or to help establish a new session.
  Follow the [adapter-wide reset safety procedure](#recovery); a new session
  alone does not exclude old host-buffered traffic.
- Read report `0x02` last and require `Ready` before any channel Output.
  `Rebooting` usually means that another program requested a reboot just before
  this one opened the adapter.
- If channels keep showing different `session_id` values, stop after a few
  attempts. Discovery attempts must be bounded.
- Do not rely on a USB serial string to be present or unique. If several
  adapters match, ask the user to choose.

Use interrupt IN and OUT for channel responses and requests. Do not use a
backend operation that requests an Input report over the control endpoint, such
as Windows `HidD_GetInputReport` or Linux hidraw `HIDIOCGINPUT`; either can
conflict with the interrupt response stream, and the adapter stalls that
request. Read-only Feature reports use the control endpoint as specified.
Because HID class clients may differ in how they handle the stall, record the
OS and backend for compatibility results and do not infer general Windows or
Linux support from a host-library test.

## I2C sentinel transfers

[Count-prefixed reads](openhidbus-protocol.md#count-prefixed-read) and
[read-direction probes](openhidbus-protocol.md#read-direction-address-probe)
need explicit host support. A host that cannot perform one of these optional
operations must reject it explicitly rather than substitute a different bus
operation.

**Count-prefixed reads.**

- Before sending, check feature bit 3 and the numeric write limit. Require
  bit 0 for a ten-bit target and bit 1 only when the caller supplies write
  data. The ten-bit address header does not count as a write.
- Reserve response capacity for `min(256, max_read)` bytes plus the common
  header, not `0xffff` bytes.
- Validate Count and the actual response counts before exposing data. Keep Count
  and reliable partial data in errors.
- `COUNT_ERROR` means the peripheral responded and cleanup was safe. It is not a
  local validation error and does not justify a retry.

A general API can return up to 255 data bytes within INFO limits. An API that
enforces an SMBus 1–32 byte block limit removes Count at that boundary. If a
target returns a valid block longer than 32, report an API error that keeps the
actual result, and do not claim that no bus activity occurred.

**Read-direction probes.** Require feature bit 4 and an explicit request from the
caller, including a request to scan addresses. Do not turn an empty read into a
probe or replace an unsupported probe with a one-byte read. Both response counts
must be zero. This is not a reliable universal device-detection method: an ACK
does not identify a peripheral, some devices do not support address-only probes,
and a target may prevent STOP after ACK. Do not interpret `BUS_ERROR` or
`BUS_TIMEOUT` as proof that no device is present.

Warn callers that a probe can [leave the bus
stuck](openhidbus-protocol.md#read-direction-address-probe). A target whose first
data bit is 0 may hold SDA low after its ACK, which blocks every device on that
bus, not only the one probed. INFO can still show state 0. If later transfers
keep returning `BUS_BUSY`, do not probe again; follow [Recovery](#recovery).

## Validating Feature reports

Check every Feature report before using any field. HID APIs differ in how they
expose report IDs. Before protocol validation, reconstruct the canonical
64-byte OHBP report by placing a separately supplied report ID in byte 0; do
not shift a buffer that already contains it. Do this for interrupt reports too:

```text
if backend returns 63 data bytes and a separate report ID:
    canonical_report = report_ID || data
else if backend returns 64 bytes:
    canonical_report = returned_buffer
else:
    reject the report
```

Then check each Feature report in this order. A value parsed from the
descriptor does not replace these checks:

1. require the exact 64-byte report length;
2. require the expected report ID;
3. validate the layout-specific signature, protocol version, enumerations,
   counts, limits, ranges, reserved fields and arithmetic;
4. reject nonzero reserved bytes; and
5. for Identity or INFO, use only one consistent snapshot from a completed
   read.

An invalid Device Identity rejects the interface before any Output write. An
invalid channel INFO excludes only that channel. An invalid System Reset status
does not confirm a reboot, refusal or channel state. See
[Feature reports](openhidbus-protocol.md#feature-reports),
[Device Identity](openhidbus-protocol.md#device-identity-report-0x01),
[I²C INFO](openhidbus-protocol.md#i²c-info),
[SPI INFO](openhidbus-protocol.md#spi-info) and
[System Reset](openhidbus-protocol.md#system-reset-report-0x02).

## Preparing a channel

Read INFO after discovery. INFO can change before a response arrives, so no
state proves that the channel is idle. Before sending any command in the table,
confirm ownership and check channel state. Earlier requests or responses can
still be present if their history is unknown.

| State | Suggested action |
| --- | --- |
| 0: Ready | On a channel this host has already cleaned and verified, use the committed clock or set the intended rate. During fresh-session discovery, require proof that no old request or response can still arrive before treating state 0 as usable. |
| 1: Inhibited | If the stream is synchronized and a reset is safe to try, the caller may request a reset and verify INFO, or leave the channel unused. |
| 2: Resetting | Send nothing. Wait a bounded time for the reset to finish or stop. Recheck INFO before proceeding. |
| 3: Clock required | SPI settings may be configured first; configuration leaves state 3 unchanged. Set a rate that suits every device on the bus before bus work, even if INFO already reports that rate. |

State 1 can appear while a reset is still running. If the reset is outstanding,
keep waiting for its response; do not send another request on that channel.

**After a clock or reset.** Check INFO as the
[protocol](openhidbus-protocol.md#channel-states) requires. A different
`session_id` means the session changed. Treat an unexpected state 3 the same
way, although it does not show when the change happened. If the check fails for
another reason, do no bus work on the channel and limit recovery attempts. An
`OK` reset response does not override a later INFO state 1.

**If the INFO read itself fails.** Keep the command's `OK` result and read again
a limited number of times. Do not resend the command: it already completed. If
no read succeeds, leave the channel unused and report that its state could not
be confirmed.

**After an SPI reset.** Compare INFO with a verified snapshot taken before the
reset: session, state, clock, polarity, select and three-wire settings, and both
delays, including `0xff` for unsupported word delay. If a setting differs, leave
the channel unused for the rest of the session; do not substitute session
defaults or reconfigure it. A successful reset leaves state 3 if no clock was
set this session, so set the clock and check INFO again before bus work.

INFO cannot synchronize the stream or authorize a reset after a transport
failure.

Clock values are nominal. OHBP does not report clock tolerance in INFO. If
the board or deployment documents a tolerance, leave margin for it and for each
target's electrical limits.

Check the rate in every `OK` clock response, and treat a violation of these
checks as a [transport failure](openhidbus-protocol.md#transport-failures).

For [I²C](openhidbus-protocol.md#i²c-clock), the returned rate must equal the
requested rate.

Bind an intended I²C rate to every transfer, counted read and probe, or capture
it from the caller's configured handle. Serialize clock preparation, its
required INFO check and the dependent bus operation as one channel-gated
sequence. A separate clock command does not reserve the rate for a later call.
If preparation fails, send no bus operation and retain the clock result and
any INFO-check failure.

For [SPI](openhidbus-protocol.md#spi-clock), compare the returned rate with the
request and the channel's pre-command INFO:

- It must be within `min_hz` to `max_hz` and no higher than the requested ceiling.
- If the ceiling is at least `max_hz`, the rate must equal `max_hz`.
- If the ceiling includes the current `clock_hz`, the rate cannot be lower
  than that clock. Requesting exactly the current rate must preserve it.

INFO does not list every supported SPI rate, so these checks cannot always prove
that the adapter selected the highest possible rate.

### SPI configuration

[`SET_CONFIG`](openhidbus-protocol.md#spi-configuration) replaces every SPI
setting at once.

**Polarity.** Configure it once per channel from the board wiring, not from
individual callers. The mask must be correct for every attached peripheral, even
ones that are not in use. For example, with an active-low peripheral on select 0
and an active-high one on select 1, the mask is `0x02`. Using `0x00` for select
0's caller would leave the select 1 peripheral selected, and both could drive the
data line. If the mask differs at the start of a session, correct it before any
exchange. Refuse a caller whose requested polarity conflicts with it, including
a conflicting `SET_CONFIG` mask before sending that command.

**Other settings.** Remember which ones each caller and peripheral needs, and
compare them with the committed settings before every exchange. If any differ,
send `SET_CONFIG` first, keeping the channel's polarity, or refuse the exchange.
When several callers share a channel, let no other caller's request run between
the `SET_CONFIG` and the exchange that depends on it. Capture the caller's
complete desired configuration and clock with the exchange, or on its
per-device handle; a separate configuration call does not reserve settings
for a later exchange. Hold the channel gate through preparation and exchange.

Read the committed settings from INFO at the start of a session and after taking
over: a new session restores the board defaults, and an earlier owner may have
left other settings. After that, track them from confirmed commands. An exchange
with the wrong settings can still return `OK`: for example, if three-wire mode
is off, the adapter may drive a line that the peripheral is also driving.

**Before sending.**

- Take the values for unchanged fields from a verified INFO snapshot.
- Check capabilities, polarity, reserved bits and delays against INFO. If the
  caller asks for something unsupported, report an error instead of substituting
  another value.
- For unsupported fields, send the fixed polarity and zero for settings and
  delays. Never send INFO's word-delay `0xff`.
- Check the timing inequality without overflow. Passing it does not prove that
  setup and cleanup fit, so `LIMIT` remains possible.

**After the response.**

- Validate correlation, status, zero counts and target, and length: 15 bytes for
  `OK`, 10 for errors. `OK` must echo the five payload bytes.
- After `OK`, check INFO's session, state, unchanged clock and all settings
  before the next request on that channel. In state 3, verify configuration
  first, then set the clock and check INFO again before exchanging.
- If valid same-session INFO contradicts the accepted settings, report the
  discrepancy and block exchanges until the settings are confirmed. The
  [post-reset restriction](#preparing-a-channel) does not apply to `SET_CONFIG`.
- After a valid execution error, check retained settings and readiness in INFO.
  A synchronized inhibited channel may need a reset.
- A lost or invalid response is a transport failure with unknown completion. Do
  not retry or recover from INFO alone.

**Automatic select.** Disable it only when the caller asks. Disabling it drives
adapter-controlled selects inactive; it does not provide manual control, and
target bit 11 must still match the committed polarity.

For an external select, check the [first-edge requirement](openhidbus-protocol.md#chip-select-polarity-and-disable)
before submitting the exchange. If the peripheral needs a clean first edge,
refuse unless SCK is known to stay at the requested CPOL until data starts
or external hardware coordinates selection. INFO does not report SCK, and
the exchange response comes too late to select the device. Before Output,
confirm that other external selects sharing the bus are inactive and the
intended select is asserted, or that external hardware will assert it before
the first data edge. It must remain selected throughout the data clocks.
For a clean-first-edge peripheral, hardware-coordinated selection must also
stay inactive through alignment. Do not send a dummy exchange to set CPOL.
Notify the select owner of aborts, resets and session changes so it can
assess the board and recheck before resuming.

After a committed response that establishes the exchange has stopped, confirm that
select is inactive and its trigger is disarmed before allowing another
exchange. Disarmed means delayed clocks, queued Output and pending actions
cannot reassert select without a new preparation.

An accepted response with unverified history may be stale and cannot alone
establish that this exchange has stopped, regardless of its status. The
caller may receive that response under the chosen history policy, but select
cleanup still needs independent board-specific evidence or the uncertain
completion procedure below.

After uncertain completion or a committed `INTERNAL` response, the exchange may
still be clocking. Immediately deasserting select, or disarming a trigger that
must hold it active, could interrupt the peripheral. Ask the select owner to
apply a board-specific safe procedure; do not assume there is a universally
safe action. The procedure may first prevent future assertions and wait for
evidence that old work and Output cannot produce clocks. Preserve a valid
`INTERNAL` status and reliable progress, while reporting that its physical
outcome remains unknown. Do not claim cleanup succeeded until select is
inactive and disarmed. If safety or cleanup cannot be confirmed, report that
alongside the original outcome and block exchanges and SPI configuration
changes. A cleanup timeout does not prove that a pending action was cancelled.

Carry physical uncertainty across disconnect, close, handover and session
change; reopening does not disarm hardware. Before a new owner exchanges,
changes SPI configuration or requests an SPI channel reset, it needs
trustworthy board-specific evidence that
external selects are inactive and disarmed, with no pending action able to
rearm them. Evidence may come from a verified handover, an independent select
owner, or a trusted board declaration that no external selects exist. An
unknown history, INFO or a new session alone is not such evidence. Keep the
affected operations blocked if the evidence is unavailable. Before a reset,
coordinate with the select owner when one exists and keep the assurance valid
through reset. If there is no reachable owner or valid evidence, do not submit
the reset. This does not replace the protocol's other reset and recovery
conditions. An attempted handover is not verified while select can remain
asserted or be rearmed.

Even after disarming, do not prepare a new external selection while earlier
SPI work or old host-buffered Output can still produce clocks on that channel.
This also applies after an unanswered automatic-select exchange. Establish a
boundary excluding both, for example a new session and exclusion of old
host-buffered traffic, or equivalent evidence. INFO, caller authorization
and an inactive select do not establish this boundary or resolve the earlier
outcome. Ordinary caller-directed continuation without external selection
remains subject to the transport-failure rules.

On abort, the peripheral may see a cleanup edge before the host can notify
the select owner. For example, with CPHA 1, an abort after 15 data edges
can leave the peripheral selected as SCK returns to idle. It may sample
the eighth bit on that edge, but [OHBP progress counts](openhidbus-protocol.md#spi-errors)
exclude it. Zero counts do not prove the peripheral ignored the byte or
that replay is safe.

The host backend or caller must reliably establish the required SCK and
selection conditions. Do not infer them from INFO, a prior mode request or a
clock command. If neither the backend nor a coordinated external controller
can establish them, reject the exchange before sending it.

**Three-wire mode.** Use board documentation to identify the shared pin, not an
assumed MOSI/MISO connection. Reads release that pin instead of transmitting
`fill`, but requests still carry `fill`. With both counts nonzero, use half
duplex.

Do not split exchanges or emulate holding a select across requests.

## Sending requests

**Limits.** Check requests against INFO before sending. The adapter discards an
oversized message without a response.

**Sequence state.** Allow one outstanding request per channel. Retain its last
sent `seq`, including after `DUPLICATE`, and choose a different nonzero value,
for example incrementing and wrapping from `0xffff` to 1. The
[adapter's check](openhidbus-protocol.md#sequence-numbers) does not replace
this check. Preserve history across [handover](#sharing-and-handover);
recovery does not resolve a timed-out operation.

**Output order.** Submit a channel's fragments in index order and ensure the
adapter cannot receive them out of order or more than once. A backend must
provide an ordering guarantee or an equivalent way to establish it; completion
of independently submitted asynchronous writes alone is not that guarantee.
If ordering cannot be established, do not send a fragmented request through
that backend. Different channels' frames may interleave. Handle an uncertain
write as described below, without sending a later fragment prematurely.

**Response admission.** Register the request before Output, but do not accept
Input as its response before the END frame has been handed to the backend for
submission. A response observed before that handoff cannot safely be
attributed to this request. Stop sending further fragments and treat it as a
transport failure; account for earlier writes and stale traffic before
allowing a later START. A stale END could have completed a partial request, so
early Input does not prove non-execution. This also applies to a single-frame
request, where START and END share one frame.

Coordinate the END handoff and Input dispatch so they agree on whether the
handoff has begun, and so an early Input failure prevents a later END handoff.
Once handoff has begun, a matching response may arrive before the backend
reports write completion. Validate it, but keep it **provisional** until the
END submission has a terminal result: one that cannot later be contradicted
by another completion for that submission. A timeout is terminal only if the
backend will not later report a different completion; it does not prove that
the frame was removed from a queue. If the backend cannot establish whether a
later completion is possible, treat the submission as nonterminal.

On a terminal write result, reconcile delivery evidence before committing the
response. First ask whether a current or stale END could have completed this
request before the adapter produced the response. If evidence excludes that
possibility, the response cannot be its result: report a transport failure.
An END that may arrive later does not make the earlier response attributable.
Otherwise, commit the validated response under the chosen history policy.
Keep tracking any write that can still arrive, and do not release the channel
for another request until the ordering and recovery rules permit it.

If the deadline expires before the write has a terminal result, report a
transport failure rather than a committed peer result. If the session ends
first, report the session end instead. In either case report the outstanding
request as completion unknown. Delivery evidence may be reported separately;
it does not replace that outcome. Retain the provisional response and
unresolved write evidence for possible internal reconciliation in the same
session, but do not later present the response as the caller's result. Expose
any backend call that cannot be bounded. A response committed with unverified
history can still be stale; this procedure does not establish stream
synchronization.

If a provisional `OK` for a clock, channel reset or SPI configuration could
belong to the request, block further channel requests while its attribution
remains unresolved. Still attempt the INFO read required after transport
failure and report a failed read. If later evidence reliably attributes the
response in the same session, retain its expected values and perform the
required post-command INFO check before another channel request. Submit that
read after attribution, and apply the normal discrepancy and SPI-reset
restrictions. Do not change the outcome already reported to the caller. A
matching response or a late successful write alone does not necessarily
establish attribution. If attribution is excluded, discard that candidate
without treating its `OK` as the command result. If it cannot be resolved,
leave the channel unused or establish a new session and exclude old traffic
before reuse; a caller's acceptance of uncertainty alone does not complete a
possible pending check. A session change discards the old session's pending
check, not the previously reported outcome.

**Wait time.** Keep four limits separate:

```text
adapter preparation limit = operation_ms
host response deadline    = operation_ms + backend USB-delivery allowance
total wait limit          = longer than the response deadline; includes USB suspend
backend I/O deadline      = the backend operation's own bounded wait
```

The adapter's `operation_ms` starts when it accepts END, not when the host
starts waiting. The host cannot normally observe that acceptance. After
acquiring the channel gate and registering the request, start the response
deadline and total wait limit immediately before submitting its first Output
frame. Both include host submission and delivery time; neither includes the
earlier wait for admission or channel preparation. Each backend I/O deadline
starts with its own call. Any separate admission or preparation limit is host
policy and must not consume the response budget.

The delivery allowance covers one polling interval for each pending Output and
expected Input frame, plus time for other channels, OS buffering and scheduling.
Two Output and three Input frames at 1 ms need at least 5 ms extra. OHBP sets
no upper bound on delivery, so the allowance is host policy, not a guarantee
that every response arrives before the deadline. The total wait limit starts at
the same event and includes suspended time.

Exclude [USB suspend](openhidbus-protocol.md#time-limits) from the host
response deadline, including selective suspend while the computer is awake.
Use reliable USB suspend and resume timestamps for the adapter to pause each
outstanding request's timer and resume it with its remaining time, not a
fresh budget. Count each interval only once. A sleeping computer or a
backend timeout alone does not establish when USB was suspended.

If the backend cannot establish these intervals, do one of the following:

- prevent USB suspend while a request is outstanding, if the backend can
  guarantee it; or
- use the [total wait limit alone](openhidbus-protocol.md#time-limits), instead of
  declaring a failure at a response deadline measured in elapsed time.

The second option is safe but slower: a lost response is reported only at the
total wait limit. Document which option the backend uses. Keep backend I/O waits
bounded even during suspend.

**Staying resumed.** The [host resumes USB](openhidbus-protocol.md#suspend-and-resume),
not the adapter. Where the backend allows it, prevent selective suspend while any
request is outstanding, and allow it again when none are. Before the computer
sleeps, let outstanding requests finish if possible.

The total wait limit is the backstop if USB never resumes. Start with 30 seconds
beyond the response deadline (*unmeasured*), and make it configurable. Measure it
with a clock that keeps running during USB suspend, and document whether that
clock also runs while the computer sleeps. When the limit is reached, report
the transport failure and the outstanding request's unknown completion.

A backend read timeout ends that read call, not the OHBP wait. Continue
bounded reads until a valid response, a transport failure or a host limit.
At the limit, report a transport failure even if delivery remains possible.
Do not treat a write timeout as permission to repeat the write: a fragment
may already have arrived or remain queued.

If the device disconnects or the handle becomes invalid, stop waiting at once.
Preserve any committed response, but handle a provisional response as above.
Report unresolved requests as completion unknown. Report any evidence about
END delivery separately. A pending non-END frame may still affect the stream.
A disconnect also ends the session. Do not treat reports read through a new
handle as responses to those requests.

For a write timeout, account for the timed-out fragment and every prior
submission:

- Continue with the next fragment only if the backend establishes that all
  prior fragments arrived exactly once and in order, and no earlier write
  can still arrive. Otherwise do not submit the next fragment or resend an
  uncertain one. Await a definitive write completion when available, within
  the applicable limits; report any backend call that cannot be bounded.
- If neither the current END nor any stale END that could complete this request
  has reached or can still reach the adapter, retain that delivery evidence.
  If the outstanding request fails or its session ends, report completion
  unknown. Before a later caller-directed START, also exclude old frames that
  could arrive after it; it can then replace the partial message.
- If END may have arrived or may still arrive, keep tracking the request and
  reading for a response through its applicable deadline. Never send a
  replacement merely because the write timed out.
- If END was not submitted but an earlier non-END fragment may still arrive,
  submit neither END nor a new START until its delivery and ordering are
  resolved. At the limit report the failure; keep later START blocked until
  old frames are excluded, and do not claim a clean stream.

Stop issuing further fragments when abandoning a message; do not assume that
cancelling a backend call removes a frame already queued. None of these paths
automatically replays a request.

**Input queue.** Operating systems buffer a limited number of Input reports and
may drop reports when the buffer is full. If the queue is empty before the
requests are sent, this conservative check reserves enough space for every
complete response:

```text
sum of ceil(max_message_size / 60) over outstanding requests
    <= Input reports the backend can hold
```

While requests are in flight, buffered frames plus the most that can still
arrive must fit the queue. Count each frame once, and include other possible
reports, such as recovery and handover traffic.

This check does not prove lossless handling. If the capacity or buffered traffic
is unknown, one request per interface reduces pressure but cannot guarantee that
even one response fits. Read continuously and report the limitation. Do not
claim losslessness without evidence, or use that backend where losslessness is
required but unproven.

Reported overflow or proven Input loss is a transport failure for every channel
whose response could occupy that queue. Stop outstanding operations, preserve
unknown outcomes and read their status. Generic I/O errors alone do not prove
overflow or report loss.

## Reading results

Process each Input response in this order:

1. validate the HID report and identify its channel;
2. before buffering any fragment on an active channel, check that the channel
   has an outstanding request whose END handoff has begun. Otherwise stop
   further Output on that channel and treat the Input as a transport failure,
   subject to the failed-channel late-Input rules;
3. validate the frame fields, reassemble the complete message and check that
   it contains the full 10-byte header;
4. compare `seq`, `cmd` and `target`, then validate the status, length, counts
   and data for that command;
5. reconcile the END submission and commit the validated result as described
   under [response admission](#sending-requests); and
6. complete any required INFO check before the next request.

For a successful clock, reset or SPI configuration, preserve the committed
command result if the required INFO check fails or the session ends. Complete
the check before the next request, as required by the protocol, and apply any
remaining restrictions.

An unexpected report or a failed frame or response validation is a transport
failure, not a command result. A failed INFO read alone is not.

Use a reader or event loop while requests are outstanding. Backend timeout
ends only that read call; retain unread Input and the request until:

- **A response arrives.** Validate and reconcile it before committing the
  result. Before the next request,
  perform the required [INFO check](openhidbus-protocol.md#channel-states)
  after a successful clock, reset or SPI configuration command.
- **The channel has a transport failure or the session ends before a valid
  response.** Report the outstanding request as completion unknown. Read
  status after a transport failure; only a caller-requested later operation
  can proceed. A session change requires rediscovery.

**Interpreting bus results.** I²C `OK` means that the device ACKed. It may still
be busy inside, for example with an EEPROM write. SPI `OK` does not show that a
device was there or accepted the data. After an I²C failure, the device may still
hold the bus and may have acted on the request, even if both counts are zero.

## Handling failures

When sending a request fails, what the host knows decides the next step:

| What the host knows | Meaning | Next step |
| --- | --- | --- |
| Neither the current END nor any stale END capable of completing this request reached or can still reach the adapter; no old frame can arrive after the next START | Evidence excludes completion through those END frames | Report an outstanding request's transport failure or session end as completion unknown; after applicable INFO and pending-check requirements, a caller may request a new operation whose START replaces the partial message |
| END may have reached the adapter or may still arrive | Stream not safe to reuse yet | Keep waiting for a valid response; do not send a replacement |
| END was not submitted but an earlier non-END frame may still arrive | Partial message and ordering are uncertain | Resolve or exclude old frames before continuing or sending a new START; do not resend the uncertain frame |
| No response is committed in time | Transport failure | Report the outstanding request as completion unknown; report delivery evidence separately and do not infer execution from INFO |

After a transport failure on one channel, the host can keep using independently
tracked channels. Drop late Input for the failed channel while no new request is
outstanding. Read fresh INFO before a caller-requested next operation; this
does not prove that earlier traffic is gone or that the adapter is idle. If the
adapter is still busy with the earlier request, it drops new Output without a
response. A delayed earlier response with different correlation fields causes
another transport failure; one that matches the later request may be mistaken
for its response. Caller authorization does not resolve either condition.

A new session and exclusion of old host-buffered Input and writes provide a
cleaner boundary; a new session alone does not clear host-side queues.

Report unknown completion to the application, which decides whether repetition
is safe. `DUPLICATE` means this copy did not execute; an earlier copy may have.
If that could be the same operation with an unknown outcome, do not replay it
automatically. A known unrelated earlier request means this operation was
rejected without execution.

`RESOURCE_BUSY` means execution never began. With `BUS_BUSY`, the adapter
tried to acquire the I²C bus but never sent START. In either case, no bus
transaction began. The caller may request a new operation with a new `seq`;
do not automatically repeat the request.

After a transfer, exchange, clock or SPI configuration returns `BUS_TIMEOUT`
or `BUS_ERROR`, read INFO before more work. The adapter
[may have inhibited it](openhidbus-protocol.md#channel-states). After a NACK or
`ARBITRATION_LOST` the read is optional. NACKs are common when scanning a bus or
waiting for an EEPROM, and an inhibited channel answers the next transfer with
`CONTROLLER_INHIBITED` without running it.

After `INTERNAL`, do not assume SPI clocks stopped, selects are inactive or
the three-wire line is released. A channel reset may recover the channel if
it is safe to attempt. Use the channel again only after reset returns `OK` and
INFO passes the [post-reset checks](#preparing-a-channel), including retained
settings on SPI. Reset does not reveal the original operation's outcome. If
reset cannot safely be attempted or verified, leave the channel unused.

## Detecting a session change

A USB reset can go unnoticed by the application. An open handle does not prove
continuity. Test how the chosen backend handles pending writes and buffered
Input across resets.
For a System Reset, USB-stack removal does not guarantee that the application
receives a removal notification.

- Use reset and removal events where the platform has them.
- Compare `session_id` only after validating INFO: when opening or
  resuming the adapter, and after every clock, reset or successful SPI
  configuration command. Compare it with Device Identity's adapter-wide ID;
  channel INFO fields are copies, not reset counters.
- Treat unexpected state 3 or `CLOCK_NOT_SET` as a possible session change.

On a session change:

1. stop all channels and forget cached INFO, clocks and committed SPI settings;
2. cancel or wait for old writes, including System Reset, and discard buffered
   Input;
3. repeat discovery. For verified recovery, do not send on a channel that changed from state 3 or 1 to
   state 0 before this host sent a clock command; that is evidence that old
   Output ran in the new session. Re-establish a clean session, or leave the
   channel unused, unless the backend proves that no old request or response
   can still execute or arrive. Once the channel is clean, set the intended
   clock even if INFO already reports the same rate; and
4. on SPI, compare the channel's polarity and the caller's other
   [settings](#spi-configuration) with INFO and restore them if they differ. The
   new session starts with board defaults.

A matching `session_id` or a higher `seq` does not prove that old traffic is
gone. The user decides whether to proceed or request a new session.

## Sharing and handover

The adapter can't tell programs apart, so only one should own the interface at a
time. Independent HID clients, including browser applications using WebHID,
may access the same interface outside a host library's control. The user or
deployment must prevent competing access; OS permissions or exclusive opens
can help where supported, but must not be assumed. Conflicting access can
disrupt requests and responses or leave outcomes uncertain.

A new owner can continue with verified history in the current session only if:

- no request from an earlier owner is unanswered or still waiting to be sent;
- no Input from an earlier owner can be mistaken for its own;
- for each channel it will use, it knows the previous request's `seq` or can
  establish that no request has been sent in this session; and
- the channels it uses have had no transport failure and it can establish
  their [eligibility and pending INFO checks](openhidbus-protocol.md#usb-sessions).

It then checks each channel's state and clock and, on SPI, its
[settings](#spi-configuration), which an earlier owner may have changed. If
sequence history is unknown, start a new session and exclude old traffic, or
leave that channel unused. Do not send a trial request to discover the last
`seq`: it could execute. If the user directs an operation with unknown history,
stale traffic or an earlier operation may be mistaken for the current one.
Randomizing the initial `seq` can reduce repeated sequence
collisions, but does not establish synchronization or rule out a collision.

Options, simplest first:

| Method | Suits |
| --- | --- |
| Start a new session and exclude old traffic | Any case, including an unknown earlier owner |
| Keep one process open that serves all clients (a broker) | Several programs, or frequent short commands |
| Clean handover | Programs that run one after another and cooperate |
| Verified takeover | Taking over after a crash when sequence history is known and earlier traffic can be excluded |

**Clean handover.** The earlier owner has valid responses to every request,
no queued Output and no transport failure. Pass that evidence through a
trusted handover, together with each channel's sequence history, whether a
clock command succeeded this session, any session-long restriction and any
pending [INFO verification](openhidbus-protocol.md#channel-states).

For a pending check, pass the command and expected session, state and clock.
Include the accepted settings for `SET_CONFIG` or the verified pre-reset
settings for an SPI reset. Compare fresh INFO against those values before
the next channel request. A known SPI reset mismatch still bars use for the
rest of the session; do not send corrective `SET_CONFIG`. If the history
needed to establish eligibility is missing, the user decides whether to
proceed or establish a new session.

**Inhibited channels.** State 1 hides whether the clock was set. Even a
successful clock command can leave `clock_hz` at the startup rate. Use trusted
clock history to [verify a successful reset](#preparing-a-channel): expect
state 0 if set, otherwise 3, absent a later fault. If that history is unknown,
leave the inhibited channel unused or start a new session and exclude old
traffic. Do not reset it to guess its history.

**Verifying history.** Under exclusive access, a backend can establish a
stronger boundary by excluding outstanding or arriving earlier requests and
mistakable earlier Input. Quiet time, empty Input and matching IDs are
insufficient: `operation_ms` bounds preparation, not delivery.
Independently tracked other-channel requests need not finish first. A new
session alone does not exclude host-buffered traffic; unresolved earlier
operations remain completion unknown and are not replayed.

## Recovery

Use the narrowest recovery boundary that applies:

1. A synchronized state-1 channel may use channel reset, if safe to try.
2. After a channel transport failure, report the error and read INFO. The user
   decides whether to request another operation or a new USB session.
3. An adapter-wide failure or failed session recovery may require an
   authorized System Reset or host-driven USB reset.
4. A device that remains unavailable may require manual power reset.

**Before a host-directed adapter-wide reset.** System Reset and USB reset can
affect every channel, including SPI channels not used by the current caller.
Stop admitting new channel work and assess each affected board with its
external-select owners. Use a board-specific procedure that accounts for
active or uncertain work, select triggers, pin changes and the reset itself.
Do not force deselection while it could interrupt work unless that procedure
explicitly permits it. Keep the agreed safety measures in force through reset.
A trusted board declaration that no external selects exist can establish that
there is no external-select owner to notify.

If an owner is unavailable, the board is unknown, or the procedure cannot
establish that the requested reset is safe, do not issue it. Report the
limitation and leave affected channels blocked; request a board-specific
operator procedure instead. The operator may carry out an independent physical
recovery under that procedure; the host must not silently bypass its checks.
Also follow the protocol's ownership and old-traffic requirements. An
unexpected disconnect or reset cannot be assessed in advance: notify owners
when detected, preserve uncertainty and re-establish safety before reuse.

| Problem | What helps |
| --- | --- |
| State 1, `INTERNAL` or `CONTROLLER_INHIBITED` with a synchronized stream | [Channel reset](openhidbus-protocol.md#channel-reset) if safe to try |
| Channel reset returns `RESOURCE_BUSY` | The reset did not run; the caller may request a new attempt with a new `seq` after a bounded delay |
| Channel reset returns `CONTROLLER_INHIBITED` | Resolve the unsafe condition before considering another reset |
| Channel reset returns `BUS_TIMEOUT` or `BUS_ERROR` | Leave the channel unused; consider authorized broader recovery if it is needed |
| Channel reset returns `INTERNAL` | Leave the channel inhibited; consider authorized broader recovery if it is needed |
| Transport failure | Read INFO; the user may request another operation or a new session |
| Adapter doesn't respond or doesn't come back | USB reset, then a manual power reset |
| I²C keeps returning `BUS_BUSY` | A device may be holding the bus, for example after a read-direction probe. No OHBP or USB reset is guaranteed to free it. Reset or power-cycle that device, using a board-specific method, then try again |

**Example.** An SPI write times out at the host. Even if INFO shows state 1,
leave the channel alone and report completion unknown. An authorized USB
reset can start a new session without rebooting the adapter. If a reboot is
needed instead, use System Reset. First perform the board-specific assessment
above. In either case, exclude stale traffic, repeat discovery, restore the
[SPI settings](#spi-configuration) and set the clock before resuming
transfers. Never replay the write automatically.

Suggested policy:

- For each channel reset that returns `RESOURCE_BUSY`, report the result; a
  later attempt requires a separate caller request. A caller may use a bounded
  delay between attempts; any chosen limit is host policy, not a measured
  requirement. Do not repeat a reset with uncertain completion.
- Reboot only on an explicit caller request, because it interrupts every
  channel. First let requests on healthy channels finish; if every channel is
  affected, stop them all at once. If channel traffic is unresolved, follow the
  [ownership and reboot
  rules](openhidbus-protocol.md#usb-sessions).
- Wait up to 5000 ms for the adapter to return (*unmeasured*), and make this
  configurable. Start timing when the write completes or fails.
- If the write is not confirmed and no usable new session appears, a separate
  caller request may initiate a host-driven USB reset if the backend and
  operating system support it and the board-specific assessment permits it.
  Otherwise, stop and require an authorized physical reconnect or power cycle
  under the board procedure. Do not send another System Reset write while
  acceptance of the earlier one is uncertain.
- After a manual power reset, ask the operator to confirm that power was
  removed; enumeration alone does not show it. If the channel still fails, stop.

What the reboot write tells the host:

| Result of the write | Next step |
| --- | --- |
| Completes | The reboot was accepted. Keep channel traffic stopped and wait for the adapter to return after restart |
| Stalls | The control request did not complete successfully. Read report `0x02`. `Rebooting` or a disconnect: wait for the adapter to return. `Ready`: no reboot is currently indicated; treat the write as rejected or unconfirmed according to what the backend can establish |
| Times out or fails in another way | Wait for a new session without retrying. A session change alone does not resolve acceptance or prove restart. If no usable session appears and the backend cannot force one, stop and require physical disconnect/reconnect or power cycling |

Before using the returned device, confirm that it is the intended adapter. The
signature and version identify a candidate protocol layout, but they do not
prove compatibility or identity. Pin the specification revision used for
implementation and interoperability testing. A unique serial
string, with the USB topology or trusted host configuration, can help select
the adapter, but none of these authenticates the device. Security-sensitive use
needs explicit trusted configuration or user confirmation. If identity is
unclear, ask the user, or stop if the system is unattended.

After an [accepted reboot](openhidbus-protocol.md#system-reset-report-0x02) or an
observation of `Rebooting`, USB reconfiguration can change `session_id` before
detach. Keep the original deadline and do not resend the reboot. Once the write
has completed or `Rebooting` has been seen, a later valid `Ready` from the same
adapter confirms the restart. `Rebooting` means keep waiting; an unreadable or
invalid report confirms nothing. Repeat discovery before resuming channel traffic.
If the adapter's return cannot be confirmed in time, stop and report that
reboot completion is unconfirmed.

## Access and logging

- Limit access to the HID device with operating system permissions or a broker.
  Anyone who can open it can drive the buses and reboot the adapter.
- Do not treat VID/PID, the protocol signature, names or serial strings as
  authentication. Require user selection or trusted configuration before
  accessing a bus, especially when several candidate adapters are present.
- Log protocol errors, channel-state changes, session changes, status codes and
  diagnostic counters, but do not record bus payloads or target addresses by
  default.
