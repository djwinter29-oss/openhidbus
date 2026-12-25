# OpenHIDBus protocol reference

This reference describes an evolving design with revised Device Identity,
I²C INFO and SPI INFO layouts, read-only channel INFO, clock and reset
commands in the data stream, START-based recovery, and ignored unused frame
bytes. It proposes a common channel-message envelope without an epoch and
allows responses to carry reliable partial receive data. It is not a
replacement for the authoritative
[protocol specification](../../spec/openhidbus-protocol.md); these changes
are not part of the current wire specification and are wire-incompatible
with OHBP 0.2.

This document defines wire formats and observable protocol behavior, not
adapter or host implementation techniques. The accompanying
[draft conformance scenarios](openhidbus-conformance-scenarios.md) illustrate
expected behavior; they are not executable vectors or validation evidence.

## Overview

OpenHIDBus Protocol (OHBP) is a proposed vendor-neutral USB HID protocol
for host-controlled I²C and SPI master transactions. It is not an official
USB standard. An adapter exposes one OHBP HID interface, with a read-only
Device Identity Feature report and separate report IDs for each channel.

Each channel represents an I²C or SPI controller. The host discovers the
adapter and channel capabilities, then sends a request and receives a
response. A bus request represents a complete transaction or exchange.
Independent channels have separate transaction state. Targets on the same
controller share a channel and their operations are serialized; a physical
bus is not exposed as multiple channel aliases.

Release the protocol, host software and firmware together, using matching
protocol versions. The host checks the signature and version before
accessing a channel; this design does not use version negotiation.

## Channel stream protocol

The proposed channel stream protocol defines a reusable message envelope
and transaction lifecycle above [HID message framing](#hid-message-framing).
Each channel has its own stream and state. I²C and SPI use the same
envelope and define their own command-specific fields and bus behavior.
Other interface families are not part of the current profile.

### Request and response

The channel stream is strictly request-response. The host sends a request
as an Output message; the adapter returns one response as an Input message
on the same channel data report ID. The adapter does not initiate stream
messages or send unsolicited events. This applies to both bus transfers and
stream control commands.

A channel handles one request at a time. The host waits for its complete,
validated response before sending the next ordinary request on that
channel; requests are not pipelined or queued. Different channels have
independent state and can execute concurrently. A request or response may
span multiple HID frames, but those frames form one message, not multiple
requests or responses.

### Channel stream lifecycle

In a normal exchange:

1. The host sends a request with a nonzero `seq`, a `cmd` and the fields
   and data required by that command.
2. The adapter reassembles and validates the complete request before
   executing it.
3. The adapter sends one response, echoing `seq` and `cmd` and reporting
   the result in `status`. A command-defined rejection is also a response;
   it does not imply that bus work began.
4. The host reassembles the complete response, matches its channel, `seq`
   and `cmd` to the request, and validates its status, fields and data.
   The host can then issue the next request.

A successful response confirms that the command's defined work completed
before the response was sent. For transfers, an error response may contain
reliable partial receive data. Sending an Output message alone does not
establish that the operation succeeded.

**Malformed requests.** An incomplete message is not delivered to stream
processing; invalid frames are handled by [frame validation](#frame-validation).
For a completely reassembled message, the adapter discards a request shorter
than the 10-byte common header or with `seq` zero, without executing it or
sending a response. A request with a complete header and nonzero `seq`
that has invalid fields or length receives an error response echoing `seq`
and `cmd`, unless it is a duplicate, superseded or interrupted. It does
not start new bus work; a valid Output START may still abort earlier work.
The channel and command definitions specify the applicable error status.

**Request validation order.** After reassembly, process the first applicable
condition below; do not continue to later checks:

1. Discard a message shorter than the common header or with `seq` zero.
2. Reject a remembered sequence with `DUPLICATE`.
3. Reject an unassigned command with `UNKNOWN_COMMAND`.
4. Reject an invalid command-specific length or reserved field with `MALFORMED`.
5. Reject an invalid address, select, count combination or control parameter
   with `INVALID`.
6. Reject an unsupported capability or setting with `UNSUPPORTED`.
7. Reject a count exceeding an advertised limit with `LIMIT`.
8. Reject an inhibited channel with `CONTROLLER_INHIBITED`, except that
   reset may be attempted when safe as described in [recovery](#recover).
9. Execute the command; an I²C transfer first checks bus availability.

Pre-execution rejections echo `seq`, `cmd` and `target`, return zero counts
and contain no command data. A framing discard occurs before this order
and does not produce a response. These checks do not start new bus work,
although an earlier valid Output START may have requested an abort.

**Duplicate sequences.** Each channel remembers the `seq` of the last
request for which it prepared a primary response, regardless of that
response's status or delivery. After checking for a complete header and
nonzero `seq`, the adapter rejects a request using that value with
`DUPLICATE`, before command-specific validation or execution. A
`DUPLICATE` response does not replace the remembered value or replay the
earlier response. Superseding a request before its response is prepared
does not record its sequence. A successful channel reset clears the
remembered value before its own response is prepared, so the reset's
sequence then becomes the remembered value. A new USB session clears it.
This check applies to control commands as well as transfers; it is not
general deduplication and does not permit automatic retries.

**Failures and recovery.** Transport failure can prevent a request or
response from arriving. The host chooses its timeout and recovery policy.
A missing or invalid response can leave completion unknown; neither a
reset nor a later response undoes bus effects or permits automatic replay.

During [START recovery](#recover), an Output START can supersede an earlier
request and request an abort. A replacement message can be reassembled
while earlier work is being aborted. It does not execute until complete
and safe cleanup is established, except for a permitted safe reset attempt
on an inhibited channel. The earlier response can be suppressed; there
is no guarantee that the host receives a response to that request.
Reassembly does not create a transaction queue.

The host must not mistake stale traffic for the current transaction. A
replacement uses a sequence different from the earlier request and from
any sequence the adapter might remember as the last completed one. Any
nonzero 16-bit sequence can be reused only after the host establishes that
stale traffic with that value cannot affect the new transaction. This
applies when the sequence wraps as well as after a timeout, reset or
ownership change. If a safe sequence cannot be selected, the host stops
using the channel. The host and backend determine how to establish that
boundary; a timeout, reset request or sequence alone does not prove that
stale traffic has been cleared. Earlier Output must also be settled
regardless of sequence, as described in [recovery](#recover).

To establish a reusable sequence boundary, the host and backend must
jointly ensure that:

- Earlier Output has completed or has been canceled so it cannot later
  arrive at the adapter's USB endpoint. Output already received by the
  adapter is subject to the device-side ordering rules below.
- Earlier Input cannot be delivered after the boundary, including data
  buffered by the backend, and any partial Input message has been discarded.
- The adapter has no earlier request or response that can subsequently
  produce traffic for that boundary.

The host must handle Input reports by channel and preserve report
boundaries and per-channel delivery order, including for reports already
submitted to the transport. Earlier Output must be settled so none can
arrive at the adapter's USB endpoint after the boundary. Completion or
cancellation is sufficient only when the backend guarantees that property.

With these guarantees, the host may discard earlier partial Input for the
affected channel and consume Input in order through a complete, validated
replacement reset response. The adapter's response ordering ensures no
older response frame can arrive after that response begins. Other
channels' Input must still be demultiplexed normally. The successful reset
establishes safe cleanup on the adapter; it does not determine the old
operation's result. For ordinary completed exchanges, the same backend
guarantees and response ordering are needed before reusing a sequence.
A new USB session is a boundary only if the backend excludes traffic from
the old session. If the necessary guarantees are unavailable, the host
cannot safely reuse the sequence and must stop using the channel.

### Channel control

Each channel's INFO Feature report is read-only. The adapter stalls every
`SET_REPORT` to a channel INFO report; such a write does not change the
channel or start bus work. Control commands use the same request-response
stream as bus transactions. The proposed commands and their details belong
to the [I²C](#i²c-commands) and [SPI](#spi-commands) channel definitions.

If the stream cannot be used, the host can use the fallback described in
[recovery](#recover). The host must match a response to its request
without mistaking stale traffic for it. START and an INFO read alone do
not establish a safe recovery boundary.

## HID message framing

HID message framing carries channel messages in both directions. The data
report ID selects the channel. Each channel maintains its own framing
state in each direction. All channels share one interrupt OUT endpoint for
Output reports and one interrupt IN endpoint for Input reports; Feature
reports use the USB control endpoint.

![A sender divides a message into HID frames, and the receiver reassembles the complete message before passing it to the channel stream protocol.](../diagrams/hid-message-flow.svg)

### Responsibilities

| Role | Responsibility |
| --- | --- |
| Sender | Split messages into frames and coordinate their order for each channel and direction |
| Receiver | Validate and reassemble frames within channel limits, and deliver only complete messages |
| HID backend | Preserve report boundaries and per-channel ordering, or report that it cannot |
| Channel stream protocol | Define commands, transaction lifecycle, results, safe abort and reset behavior |

For Output reports, the host sends and the adapter receives. For Input
reports, their roles are reversed. Framing alone does not guarantee bus
execution: a timeout, a completed HID write or a valid frame is not proof
that a transaction succeeded.

### Message boundaries

Each message runs from START through END. The sender must prevent messages
from interleaving on the same channel and direction. Frames from different
channels may interleave, so independent channels can proceed concurrently.
A new START may supersede an incomplete message for
[recovery](#recover).

These boundaries provide ordering, not guaranteed delivery, execution,
rollback or safe replay. The channel stream protocol defines how messages
relate to bus transactions and exchanges.

The adapter must process received Output frames for each channel in USB
receipt order. A later START must not overtake an earlier received frame;
host-side write completion alone does not establish that the earlier frame
has been processed. If the adapter cannot maintain this ordering, it must
inhibit the channel, attempt to abort active work and require recovery
rather than execute potentially stale traffic. Inhibition alone does not
prove that active hardware has stopped.

All channels share the Input endpoint. A response frame is eligible when
its contents are final, its preceding frame has completed, and no
channel-specific recovery or USB event prevents sending it. While a frame
is continuously eligible, no other single channel may send more than one
frame before it. An ineligible channel must not block other eligible
channels. This bounds scheduling opportunities, not USB delivery time: if
the host stops reading or USB is suspended, every channel's delivery can
stall.

### Frames

The transport uses the frame layout in the current
[specification](../../spec/openhidbus-protocol.md#frame-and-message-sizes).
Each frame is a 64-byte HID data report: one report ID byte, a three-byte
frame header and a 60-byte fragment area.

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | Identifies the channel; the same ID is used for Output and Input |
| 1 | 1 | `frame_flags` | Bit 0: START; bit 1: END; bits 2–7: reserved, zero |
| 2 | 1 | `fragment_index` | Zero for START, then increases by one per frame |
| 3 | 1 | `fragment_length` | Number of message bytes in `fragment_data`, from 1 to 60 |
| 4 | 60 | `fragment_data` | Message fragment followed by unused bytes |

Report offsets include the report ID; the specification's frame-header
offsets exclude it. Message-layout offsets exclude both the report ID and
the frame header.

START marks the first frame and END marks the last. A single-frame message
sets both flags. Each non-final frame carries 60 message bytes; the final
frame carries 1 to 60 message bytes. The receiver validates
`fragment_length` and ignores the remaining bytes in the fragment area,
regardless of their values. Senders must initialize the entire report and
must not expose stale or sensitive data in unused bytes.

Frames carry neither a version nor a direction: the Device Identity report
supplies the version, and the HID report type supplies the direction.

#### Examples

![One 64-byte report with the channel ID, header 03 00 23, 35 message bytes and 25 unused bytes.](../diagrams/hid-single-frame-example.svg)

![Three 64-byte reports with the same channel ID: the first has header 01 00 3c and 60 message bytes; the second has header 00 01 3c and 60 message bytes; the third has header 02 02 0a, 10 message bytes and 50 unused bytes.](../diagrams/hid-three-frame-example.svg)

These examples show framing only; each message must also be valid for its
channel.

### Frame validation

Before parsing a frame, the receiver checks that the complete HID report is
64 bytes, including its report ID, and that the ID belongs to an advertised
channel's data report for that direction. A HID backend may represent the
ID separately.

The device discards a wrong-length Output report or one with an
unadvertised data ID before reassembly. It neither starts nor aborts bus
work, and the discarded report does not replace a partial message.

The host must not accept a wrong-length Input report or one with an
unadvertised data ID as a message. The channel stream protocol handles
any resulting uncertainty. If the host cannot identify the affected
channel, it stops Output on the interface and reports the failure.

A frame is invalid if:

- Reserved flag bits are set.
- `fragment_length` is zero or greater than 60.
- A non-final frame carries fewer than 60 message bytes.
- START is set without index 0, or index 0 appears without START.

Unused byte values are not validated.

### Message reassembly

The receiver reassembles frames in index order for each channel
and direction. It delivers the complete message to the channel stream
protocol, which does not need to handle HID framing. Unused fragment bytes
are not part of the message.

For an identified channel and direction, a continuation is accepted only
when a partial message exists and its index is exactly one greater than
the previous index. A missing, repeated or out-of-order index, an invalid
frame, or a fragment that would exceed `max_message_size` discards the
partial message and the offending frame. Continuations received without a
partial message are discarded. After a discard, only a valid START within
capacity can begin a new message. A valid START within capacity replaces
any partial message; an invalid START discards the partial message without
starting a replacement or requesting an abort.

The wrong-length and unadvertised-ID rules above apply before these
reassembly rules: such Output reports do not replace or discard a partial
message. A framing failure on Input does not establish the request's
outcome; the host applies the channel recovery rules.

As an exception to waiting for the complete message, an Output START can
request an abort of earlier work during [recovery](#recover).
It does not execute the replacement before that message is complete.

![Reassembly for one channel and direction: the receiver buffers the message until END, then delivers it complete. A valid START within capacity can replace a partial message; an error discards it. Output START can request abort before buffering completes.](../diagrams/hid-message-reassembly.svg)

The channel's `max_message_size` limits the reassembled message, excluding
report IDs and frame headers. Reaching that limit without END discards the
partial message. The current profile permits at most 1022 message bytes in
at most 18 frames.

For example, after accepting `01 00 3c`, a receiver discards the partial
message if it receives `04 01 3c` on the same channel and direction: `04`
sets a reserved flag bit. Later continuations are discarded until a valid
START within capacity arrives.

### Stream message protocol

The proposed stream message uses a common envelope followed by
command-specific fields and data. It is carried inside the reassembled
message, not in the HID frame header. Offsets exclude the report ID and
frame headers. Multi-byte integers are unsigned little-endian.

| Message offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 2 | `seq` | Nonzero transaction sequence, echoed in the response |
| 2 | 1 | `cmd` | Request command, echoed in the response |
| 3 | 1 | `status` | Response result; sender writes zero in a request and adapter ignores it |
| 4 | 2 | `write_count` | Requested write count; response meaning is command-specific |
| 6 | 2 | `read_count` | Requested read count; in a transfer response, the number of returned data bytes |
| 8 | 2 | `target` | Channel-specific target or control; ignored when not needed |
| 10 | Variable | Command-specific fields and data | Defined by the channel and command |

For a transfer response, `read_count` is the exact length of its data,
including on an error. Returned data must be a contiguous prefix of the
requested receive sequence, starting with its first byte; bytes after a
gap must not be returned. For half-duplex SPI this sequence begins with
the read phase; for full duplex it begins with the first clocked byte.
Return only complete, reliable bytes; if the first byte is not reliable,
return no data and set `read_count` to zero. A zero count does not prove
that no bus activity occurred. A response
`write_count` reports confirmed write progress or an explicitly defined
unknown value; its exact meaning depends on the bus.

I²C uses `target` for its address; SPI uses it for chip-select control
and settings. Commands that do not need a target ignore it; the sender's
value in that case remains undefined. Clock and reset use the same channel
stream; their command values remain unassigned. The common envelope and
partial-data responses are draft changes, not OHBP 0.2.

## Channel recovery and control

Framing defines message boundaries; the channel stream protocol defines
operation results and reset behavior. Recovery must also protect against
earlier writes and stale responses.

### Recover

After a timeout or transport failure, the host can recover the channel as
follows:

1. Treat the earlier operation's outcome as unknown, and stop and settle
   earlier Output. If Output cannot be settled, use the fallback below.
2. If the stream is usable, send a channel reset request with a different
   sequence. Its Output START requests abort of earlier work. Wait for a
   complete, matching successful reset response, and resume only if stale
   traffic is fenced and the channel can operate safely.
3. If stream recovery is unavailable or fails, stop using the channel. The
   host may establish a fresh USB session or reset the board when available.
   Reacquire ownership and rediscover the adapter and channel before reuse.
   Continue only if stale traffic is fenced and the channel can operate
   safely; otherwise report the failure.

The host chooses its timeout and recovery policy. Reset command values
remain unassigned in this draft. Neither a reset nor a reconnect establishes
the earlier operation's outcome or permits automatic replay.

In either direction, a valid START within capacity can replace a partial
message. On a busy channel, an Output START also supersedes the previous
request and requests an abort of active work; an Input START does not
abort bus work.

![Output START recovery on a busy channel: the sender settles earlier Output, then the receiver reassembles the replacement and aborts active work. Execution requires the complete message and safe cleanup; if safety cannot be established by the deadline, the channel is inhibited.](../diagrams/channel-start-recovery.svg)

The sender must stop and settle earlier Output so none arrives at the USB
endpoint after START; the backend must preserve report boundaries and
per-channel frame order.

The channel's `operation_ms` bounds abort and cleanup from acceptance of
START, excluding time suspended as described below. By that deadline, the
receiver must establish safety or publish inhibition and prevent execution.
If cleanup cannot make the controller safe, the channel remains inhibited.
A later START must not extend an existing deadline for the previous
operation or its cleanup. This bound excludes USB delivery and sender
latency; the sender uses its own finite wait. Inhibition does not mean a
stuck bus or controller has physically stopped.

For a complete request, `operation_ms` also bounds the time from
acceptance of its END frame until its response is ready, including
validation, any wait for earlier cleanup, execution and cleanup, but
excluding suspended time. A command stopped at the adapter's abort cutoff
to meet that deadline returns `BUS_TIMEOUT` if safe cleanup succeeds, or
`INTERNAL` and inhibition if safety is not established. I²C bus acquisition
that reaches the cutoff before START instead returns `BUS_BUSY` when safe; see
[I²C response handling](#i²c-response-handling). USB response delivery is
not included. Supersession may suppress the response rather than deliver
it.

Abort cannot undo bus effects. The previous operation may have completed or
partially executed, so its outcome can remain unknown; the sender must not
replay it automatically. Independent channels remain usable. A transport
failure can also prevent the replacement message from arriving in full.
The channel stream protocol defines how to identify stale messages and
communicate operation results.

After supersession, no old response frame may be delivered after the
replacement response's START. The adapter discards unsent old frames and
must settle any already submitted frame before sending that START; a frame
already in flight may arrive before it. This rule depends on ordered
per-channel delivery through the backend. If the adapter cannot establish
the ordering, it must not send the replacement START; the host times out
and uses transport or external recovery. An OK response to the replacement
confirms execution began after safe cleanup, not that the earlier outcome
is known. If cleanup fails, the channel is inhibited and a complete valid
replacement receives `CONTROLLER_INHIBITED` without executing.

While inhibited, ordinary transfers and clock changes do not execute. A
later reset may attempt recovery only if the adapter can perform that
attempt safely despite the inhibited state. A successful reset establishes
safe operation before reporting success and returns the channel to
operational state. If an attempt is unsafe or fails to establish safety,
the channel remains inhibited; external recovery may be necessary.
Neither outcome establishes the earlier operation's result.

If the sender cannot establish that earlier Output is settled, cannot send
the new START, or cannot recover ordered Input when acting as receiver, it
stops using the affected channel and reports the failure and any unknown
completion. If the affected channel cannot be identified, it stops Output
on the interface. The host chooses whether to start a fresh USB session or
use external recovery; reopening a handle alone is not proof of recovery.

### Clock and reset messages

Clock and reset use the common header and have unassigned command values.
Their requests set both counts to zero; their responses also have zero
counts. The `target` field is ignored. A nonzero request count is
`MALFORMED`. As with other commands, the adapter ignores request `status`.

A clock request contains exactly one little-endian `u32` Hz value after
the header. An OK response contains exactly one little-endian `u32` giving
the committed nominal rate. An error response contains no command data.
I²C requests an exact supported rate from 1 through 1,000,000 Hz; an
unsupported rate returns `UNSUPPORTED`. SPI requests a ceiling: the
adapter commits the highest available rate not exceeding it. Zero, an
I²C value above 1,000,000 Hz, or an SPI ceiling below `min_hz` is
`INVALID`; a ceiling at or above `max_hz` commits `max_hz`.
Pre-execution rejection does not change the clock. After an execution
failure, the host must not assume which rate was committed. It must first
settle the command, fence stale traffic and establish safe operation, then
confirm the rate through INFO before relying on it.

A reset request and response contain no command data. An OK response
means reset and safe cleanup completed, not that an earlier operation was
rolled back. Once a reset begins, the channel publishes state 2. It
stops earlier work, restores and verifies
the last committed clock, and establishes the bus-specific safe state.
For SPI, all selects must be inactive. For I²C, it must not issue STOP
after arbitration loss and need not free a target-held bus. Successful
reset publishes state 0 and the updated reset counter together before
preparing OK. An unsuccessful started reset exits state 2 and publishes
state 1 before its response. A cutoff returns `BUS_TIMEOUT` if cleanup is
safe; another execution failure with safe cleanup returns `BUS_ERROR`;
failure to establish safety returns `INTERNAL`. It cannot reset a target
or prove an earlier outcome. If the last committed clock cannot be
restored and verified, reset cannot report success. Command values remain
pending formal assignment.

### INFO snapshots and counters

Each INFO read samples the clock, state and counters as one coherent
snapshot; individual multi-byte fields must not be torn. Static
capabilities and limits remain fixed during a USB session. Diagnostic
counters are best-effort and do not establish an operation's outcome.
Before using a channel, the host checks the report ID and full length,
reserved fields and bits, and all channel-specific capability, state,
limit and timing constraints. Invalid INFO must not be used for bus access.

`counter_resets` counts successful channel resets in the current USB
session. It increments with publication of successful reset and saturates
at `0xffffffff`; it does not wrap. Once saturated, it cannot distinguish
subsequent resets and must not be used as a recovery fence. A new USB
session clears it. Channel reset does not clear the other counters.

The wrapping diagnostic counters may include confirmed progress from
superseded requests. `counter_transactions` counts transfers or exchanges
that reached bus-operation execution, even if later superseded. Execution
starts when the I²C controller attempts START after acquiring the bus, or
the SPI controller begins its attempt to assert select. A fault is counted
when a primary fault response is prepared, whether or not it is delivered;
a superseded request with no prepared response contributes no fault count.
I²C fault statuses are `0x12..0x15`; SPI fault statuses are `0x13..0x15`.

`counter_discards` counts discarded Output reports, frames and incomplete
or rejected messages only when the affected channel is identifiable.
Count each discarded item once: if an invalid frame also discards a partial
message, these are two items. Unidentifiable reports are not attributed to
a channel. Requests answered with an error response are not discarded
messages. The counter is best-effort and may omit events.

### Ownership and reconnection

On an ownership change, the new owner must establish exclusive channel
ownership, fence earlier Output and prevent stale Input from affecting a
new operation. If it cannot, it must not use the channel.

After a USB reset or reconnect, the channel owner reacquires ownership and
rediscovers the adapter and channel. The backend must not deliver reports
from an earlier USB session into the new one. Unresolved operations remain
completion unknown and are not replayed automatically.

### USB session events

A USB reset or an accepted `SET_CONFIGURATION` ends the current session.
An accepted `SET_INTERFACE` affecting the OHBP interface also ends it;
if the request is stalled, the session is unchanged. On observing session
end, the powered adapter aborts active work, attempts safe bus cleanup,
and invalidates pending requests, responses, partial frames and sequence
history. Late completion of earlier work must not affect the new session.
It restores channels to their power-up state, publishing inhibition wherever
safe operation cannot be established. Earlier Output must not execute in the
new session. The host stops submitting work, treats unresolved outcomes as
unknown and rediscovers before reuse; it must establish the Input and
Output boundaries described in [channel stream lifecycle](#channel-stream-lifecycle).
An uncertain `SET_INTERFACE` outcome requires the host to stop using the
interface and establish a new session before reuse.

When a powered adapter detects detach, it applies the same cleanup and
invalidation. Power loss may prevent a controlled STOP or select
deassertion; the host must not infer the bus outcome. Product documentation
should describe unpowered and power-up pin behavior.

Suspend and resume preserve the session and framing state. If the
available suspend power budget permits, the adapter may finish active work;
otherwise it aborts and attempts safe cleanup before reducing power.
If bus work continues during suspend, a separate real-time cutoff must
ensure completion or publication of inhibition within the operation's
remaining `operation_ms` at suspend entry, including suspended time. If
the adapter cannot enforce that cutoff, it must abort before reducing
power.
An active reset must attempt its bus abort and safe cleanup before power
is reduced; controller reinitialization may finish after resume. If safety
cannot be established, the channel is inhibited. A ready response is held
until resume, or discarded if the session ends. Suspended time is
excluded from `operation_ms` and its START cleanup bound; host timeouts
remain independent and do not authorize replay. If the adapter loses
protocol state during suspend, it must make the host observe a USB reset
or disconnect before accepting new requests.

## Report ID allocation

The report ID selects the adapter identity or a channel; it does not select
an I²C target address or an SPI chip select.

| Report ID | Report | Type and access |
| --- | --- | --- |
| `0x00` | Unused | OHBP reports are numbered |
| `0x01` | Device Identity | Read-only Feature |
| `0x20 + 2i` | I²C channel `i` INFO | Feature: read-only |
| `0x21 + 2i` | I²C channel `i` data | Output host to adapter; Input adapter to host |
| `0x40 + 2i` | SPI channel `i` INFO | Feature: read-only |
| `0x41 + 2i` | SPI channel `i` data | Output host to adapter; Input adapter to host |

Here `i` is the zero-based channel number within its family, from 0 to 15.
Only channels advertised by Device Identity are available. Each channel's
data report ID is used in both directions.

For the current allocation, access rules and reserved IDs, see the
[report ID allocation](../../spec/openhidbus-protocol.md#report-id-allocation)
in the specification. INFO access in this reference differs from it.

## Device Identity report `0x01`

This layout rearranges fields from the current
[Device Identity specification](../../spec/openhidbus-protocol.md#device-identity-report-0x01).
It is wire-incompatible with that specification: fields have different
offsets and the names are shorter. This layout uses a distinct signature
so a host can select the layout before reading its version. The signature
value and version assignment remain to be defined.

Feature report `0x01` gives the protocol version, adapter identity,
firmware version and the number of channels of each family. Read it as
described in [Accessing Feature reports](../../spec/openhidbus-protocol.md#accessing-feature-reports).
It is a 64-byte read-only Feature report: one report ID byte followed by
63 data bytes. A device stalls every write to it.

### Device Identity layout

Offsets include the report ID. The specification's Feature-report offsets
exclude it.

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x01` |
| 1 | 4 | `signature` | Signature identifying this layout; value not yet assigned |
| 5 | 8 | `mcu_name` | Controller name, informational |
| 13 | 8 | `board_name` | Board name, informational |
| 21 | 1 | `protocol_version` | Implemented protocol version |
| 22 | 1 | `firmware_major` | Firmware major |
| 23 | 1 | `firmware_minor` | Firmware minor |
| 24 | 1 | `firmware_patch` | Firmware patch |
| 25 | 1 | `i2c_count` | Number of I²C channels |
| 26 | 1 | `spi_count` | Number of SPI channels |
| 27 | 37 | `reserved` | Zero |

**`signature`** identifies this layout after the
[descriptor fingerprint](../../spec/openhidbus-host.md#identifying-an-ohbp-interface)
matches. Its four-byte value must differ from the current specification's
`OHBP` (`4f 48 42 50`); the new value is not yet assigned. A host checks
the signature before interpreting the version or other layout-dependent
fields. A host that does not recognize the signature rejects the report.
The signature does not authenticate the device.

**`mcu_name`** and **`board_name`** are informational firmware text, for
example `RP2040` and `Pico`.

* Printable ASCII (`0x20..0x7E`), NUL-padded (`0x00`) to 8 bytes; a
  name of eight characters has no NUL, and all zero means unavailable.
* For a longer name, firmware supplies an abbreviation of at most eight
  ASCII bytes.
* Every byte before the first `0x00` MUST be `0x20..0x7E`, and every
  byte after it MUST be `0x00`. Hosts MUST reject a malformed name field
  without invalidating the rest of the Identity report.
* Hosts MUST NOT select features, behaviour or compatibility from these
  names; capabilities come only from channel INFO.

An adapter can expose a unit identifier through its USB serial number.
Serial numbers may be unavailable or duplicated and do not authenticate
the adapter. If selection is ambiguous, the host requires the user to
select a device explicitly rather than relying on a missing or duplicated
serial number.

**`protocol_version`** is one octet identifying the protocol version the
device implements. There is no protocol minor field. The version value
remains to be assigned; a host uses only a matching version.

**`firmware_major`**, **`firmware_minor`** and **`firmware_patch`** are
separate octets: `01 02 03` denotes 1.2.3, while `00 00 00` means
unavailable. Together they are diagnostic only, never a compatibility or
feature test.

**`i2c_count`** and **`spi_count`** are each 0..16; they determine the
[report IDs](../../spec/openhidbus-protocol.md#report-id-allocation) in use.

* Channel numbers are dense from zero within each family.
* An adapter MAY have zero channels of either family but MUST have at
  least one channel in total.
* The counts and the physical bus behind each channel number MUST stay
  stable across reconnects while the adapter configuration is unchanged.

**Reserved bytes.** Devices MUST send them as zero. How future versions
may assign them remains to be determined.

### Validating Device Identity

Before using a channel, the host checks the report ID and full 64-byte
length, recognizes the signature and supports the reported protocol
version. For a supported version, it rejects nonzero reserved bytes,
counts above 16, or both channel counts zero. It also checks that the
advertised channels agree with the HID descriptor and validates channel
INFO before bus access. A malformed name field is handled as described
above.

The signature and descriptor identify a protocol interface; neither
establishes trust in the adapter. See the current
[host discovery rules](../../spec/openhidbus-host.md#finding-an-adapter).

## I²C

An I²C channel uses the [channel stream protocol](#channel-stream-protocol).
An I²C transfer request identifies a target address and gives write and
read counts. The response carries the result, progress counts and reliable
received bytes, including partial data when available. Each transfer
request describes one complete I²C transaction.

### I²C channel INFO

Channel `i` uses read-only Feature report `0x20 + 2i` for INFO. It reports
the channel's capabilities, limits, clock and state. Matching peers need
the revised profile; its signature and version remain unassigned.

The report is 64 bytes including its report ID. Offsets include the ID;
the specification's Feature-report offsets exclude it. Multi-byte integers
are unsigned little-endian.

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x20 + 2i` |
| 1 | 1 | `features` | Bit 0: ten-bit addressing; bit 1: write-read with repeated START; bit 2: address probe; bits 3–7: reserved, zero |
| 2 | 1 | `state` | Channel state: 0 operational, 1 inhibited, 2 resetting; other values reserved |
| 3 | 1 | `topology` | 1 single master; other values reserved |
| 4 | 2 | `max_write` | Maximum write data length in bytes, including register offsets |
| 6 | 2 | `max_read` | Maximum read data length in bytes |
| 8 | 2 | `max_message_size` | Maximum message length in bytes, excluding report ID and frame headers |
| 10 | 4 | `clock_hz` | Current nominal clock in Hz |
| 14 | 2 | `stretch_ms` | Per-stretch timeout in milliseconds; 0 disables per-stretch timing |
| 16 | 2 | `operation_ms` | Execution deadline and START-triggered cleanup bound in milliseconds |
| 18 | 4 | `counter_resets` | Completed reset count in the current USB session |
| 22 | 4 | `counter_controls` | Best-effort count of control commands that started execution |
| 26 | 4 | `counter_transactions` | Best-effort count of I²C transfers that reached execution |
| 30 | 4 | `counter_tx_bytes` | Best-effort count of confirmed I²C write data bytes |
| 34 | 4 | `counter_rx_bytes` | Best-effort count of confirmed I²C read data bytes |
| 38 | 4 | `counter_faults` | Best-effort count of prepared fault responses |
| 42 | 4 | `counter_discards` | Best-effort count of discarded Output items |
| 46 | 18 | `reserved` | Zero |

The [INFO snapshot and counter rules](#info-snapshots-and-counters) apply.

Seven-bit addressing, write and read are mandatory. The capabilities also
combine: bits 0 and 1 allow ten-bit write-read, and bits 0 and 2 allow
ten-bit probing.

INFO does not enumerate the clock rates a channel accepts. The stream
clock command requests an exact rate; support for every rate in the
allowed range must not be assumed.

**Limits and state.** `max_write` and `max_read` are positive and each
fits within `max_message_size - 10`; the message limit is 14 to 1022 bytes,
including capacity for the clock command.
`operation_ms` is nonzero, `clock_hz` is 1 to 1,000,000, and a nonzero
`stretch_ms` cannot exceed `operation_ms`. An operational channel does not
guarantee that the bus is available or a target is present.

The six diagnostic counters are best-effort `u32` values that wrap modulo
2³²; they are not proof of an operation's outcome. `counter_controls`
counts control commands that start execution, including clock and reset,
whether or not they succeed. It excludes transfers and commands rejected
before execution. TX counts acknowledged I²C write data bytes; RX counts
complete read data bytes, including the final byte when the controller
sends NACK. Both exclude address and HID framing bytes. They may include
confirmed progress from failed or superseded operations, but never
estimated progress. Channel reset does not clear these counters.

A separate byte-counter proposal appears in the
[specification](../../spec/openhidbus-protocol.md#unassigned-profile-proposal-i²c-info-and-byte-counters);
its layout differs from this draft.

#### I²C timing

The current clock and every accepted clock setting must allow each
supported maximum transfer to fit the execution deadline. For write and
read, check their respective maxima; also check both maxima together when
write-read is supported. Check ten-bit operations when advertised,
otherwise seven-bit operations. Evaluate each check without overflow:

```text
operation_ms * clock_hz >=
    1000 * (9 * (write_count + read_count + address_bytes) + conditions)
```

For seven-bit operations, `address_bytes` is one per phase and
`conditions` is 2 for write or read, or 3 for write-read. For ten-bit
operations, `address_bytes` is 2 for write and 3 for read or write-read;
`conditions` is 2 for write and 3 for read or write-read. An accepted
clock must also leave time for controller scheduling and safe cleanup.
An unsupported or budget-incompatible clock request returns `UNSUPPORTED`
without changing the clock. A host rejects INFO whose current clock fails
the nominal checks.

The nominal check does not guarantee success under clock stretching,
bus contention or other runtime delays. For nonzero `stretch_ms`, measure
a stretch while the controller requests SCL high but observes it low. In
the absence of an earlier operation cutoff, tolerate a stretch up to
`stretch_ms` and abort one exceeding
`stretch_ms + 1 + floor(stretch_ms / 8)` milliseconds. Evaluate this
bound without overflow. A zero value disables the
per-stretch timeout, not the overall execution deadline.

### I²C commands

| Command | `cmd` | Purpose and successful response |
| --- | --- | --- |
| I²C transfer | `0x20` | Run one I²C transaction; the requested bus operation has completed |
| Clock | Unassigned | Change the channel clock; the selected setting has been committed |
| Reset | Unassigned | Reset the channel; the reset has completed |

The [clock and reset messages](#clock-and-reset-messages) use this channel's
stream. Their command values remain unassigned. I²C INFO reports `clock_hz`
and `counter_resets`, but does not list the accepted clock rates.

### I²C transfer details

An I²C transfer uses the [stream message protocol](#stream-message-protocol)
and the [I²C transfer command](#i²c-commands). The header's `target` field
contains the address, which is echoed in the response. The transfer data
follows the common header:

| Message offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 10 | Variable | `data` | Request: exactly `write_count` bytes; response: exactly `read_count` reliable received bytes |

The fixed I²C transfer header is 10 bytes. A pre-execution rejection
echoes the sequence, command and address, with zero counts and no data.
Responses may include reliable partial data even on an error.

The [malformed-request rules](#channel-stream-lifecycle) apply to the
common header and I²C transfer fields.

#### Target address

For an I²C transfer, the header's `target` is a 16-bit `address` without
the R/W bit:

| Bits | Description |
| ---: | --- |
| 0–9 | Address value |
| 10–14 | Reserved, zero |
| 15 | Set for ten-bit addressing; requires feature bit 0 |

Seven-bit addresses are limited to `0x08..0x77`; ten-bit addresses may
be `0x000..0x3ff`. For example, seven-bit `0x50` is `50 00`, and ten-bit
`0x2ab` is `ab 82`. Nonzero reserved bits are MALFORMED; a seven-bit value
outside its range is INVALID.

The sender does not encode the R/W bit. The receiver forms the bus address:
seven-bit phases send `(address << 1) | direction`; ten-bit writes send
`11110 A9 A8 0` followed by `A7..A0`. A standalone ten-bit read sends
that write address, then a repeated START and `11110 A9 A8 1`. In a
ten-bit write-read, the read address after the repeated START is only
`11110 A9 A8 1`; the low address byte is not repeated.

#### Operations

Let `w` be the requested `write_count` and `r` the requested `read_count`.
`S` is START, `Sr` is repeated START and `P` is STOP.

| `w` | `r` | Operation | Bus sequence |
| ---: | ---: | --- | --- |
| >0 | 0 | Write | S, address-write, w bytes, P |
| 0 | >0 | Read | S, address-read, r bytes, P |
| >0 | >0 | Write-read | S, address-write, w bytes, Sr, address-read, r bytes, P |
| 0 | 0 | Address probe | S, address-write, P |

Write-read requires feature bit 1; probe requires bit 2 and, for a ten-bit
probe, bit 0. Unsupported operations do not start bus work. A probe sends
no dummy data; it succeeds only when the complete address is ACKed and
STOP succeeds.

OK requires all address and write bytes to be ACKed, all read bytes to be
received, the controller to ACK every read byte except the last and NACK
the last when applicable, and STOP to complete without an unresolved
controller error. An OK response contains exactly the requested read bytes.
It does not mean the target has finished internal work, such as an EEPROM
write cycle.

### I²C response handling

I²C responses follow the [channel stream lifecycle](#channel-stream-lifecycle).
An invalid or unidentifiable response leaves the outcome unknown. Unassigned
status values, including `0x02`, are protocol errors.

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire transaction completed |
| `0x01 MALFORMED` | Reserved bits or message length invalid |
| `0x03 UNKNOWN_COMMAND` | Command not assigned to the channel |
| `0x04 UNSUPPORTED` | Requested capability or clock rate not supported |
| `0x05 INVALID` | Target address or command parameter invalid |
| `0x06 LIMIT` | A requested count exceeds its limit |
| `0x07 BUS_BUSY` | Bus unavailable before START |
| `0x08 DUPLICATE` | Last remembered sequence reused |
| `0x0a CONTROLLER_INHIBITED` | Command not started because safe operation is not established |
| `0x10 ADDRESS_NACK` | Address phase rejected |
| `0x11 DATA_NACK` | Write data byte rejected |
| `0x12 ARBITRATION_LOST` | Bus ownership lost |
| `0x13 BUS_TIMEOUT` | Stretch limit or abort cutoff reached, or suspend caused an abort |
| `0x14 BUS_ERROR` | Other controller failure during execution |
| `0x15 INTERNAL` | Safe controller state lost; completion unknown and channel inhibited |

If bus acquisition reaches the operation cutoff before START, return
`BUS_BUSY` with zero counts when safe cleanup succeeds, not `BUS_TIMEOUT`.
The same applies when suspend forces an abort during acquisition.
After START, an execution cutoff or suspend abort returns `BUS_TIMEOUT`
when cleanup succeeds. If safe cleanup cannot be established, return
`INTERNAL` and inhibit the channel instead.

**Transfer counts and data**

- `OK` returns `write_count = w`, `read_count = r` and exactly `r` read bytes.
- Pre-execution rejections (`0x01`, `0x03..0x08`, `0x0a`) return zero
  counts and no data. Errors `0x10..0x15` may return reliable partial data.
- `write_count` includes only ACKed write data bytes. For an active write
  on `0x10..0x15`, `0xffff` means unknown write progress.
- `read_count` is the length of the returned reliable data, never an
  unknown-progress marker. Known counts cannot exceed the request; an
  unused direction has count zero.
- `INTERNAL` means completion is unknown and the channel is inhibited.
  Use the confirmed count if known or `0xffff` for unknown active-write
  progress; a request without a write phase returns zero.

These count and data rules apply to transfers, not the clock and reset
payloads defined in [clock and reset messages](#clock-and-reset-messages).

**I²C error rules**

- For write-read, a nonzero read count requires the entire write phase to
  have completed.
- `DATA_NACK` requires a write phase, no read progress, and a short or
  unknown write count.
- `ADDRESS_NACK` has zero read count and either zero write count for the
  first address or the full write count for the read address.
- On failure, attempt STOP if still in control and possible, then release
  the controller's bus drives. After arbitration loss, release the bus
  without generating STOP. Do not generate extra data clocks or perform
  an implicit bus clear. If safe cleanup cannot be established, return
  `INTERNAL` and inhibit the channel.

Even zero returned data does not prove that the transaction had no side effects.

## SPI

An SPI channel uses the [channel stream protocol](#channel-stream-protocol).
An exchange uses `target` for its chip select and SPI settings. One exchange
asserts a chip select, clocks the bytes and deasserts it.

### SPI channel INFO

Channel `i` uses read-only Feature report `0x40 + 2i` for INFO. Like I²C
INFO, it groups capabilities, limits, timing and counters. This layout is
a draft; matching peers need the revised profile.

The report is 64 bytes including its report ID. Offsets include the ID.
Multi-byte integers are unsigned little-endian.

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x40 + 2i` |
| 1 | 1 | `features` | Bit 0: LSB first; bits 1–3: reserved, zero; bits 4–7: SPI modes 0–3 |
| 2 | 1 | `state` | Channel state: 0 operational, 1 inhibited, 2 resetting; other values reserved |
| 3 | 1 | `cs_count` | Number of chip selects |
| 4 | 1 | `cs_high` | Bit `n`: select `n` is active-high; otherwise active-low |
| 5 | 2 | `max_write` | Maximum requested transmit data length in bytes |
| 7 | 2 | `max_read` | Maximum requested receive data length in bytes |
| 9 | 2 | `max_exchange` | Maximum bytes clocked in one exchange |
| 11 | 2 | `max_message_size` | Maximum message length in bytes, excluding report ID and frame headers |
| 13 | 4 | `clock_hz` | Current nominal clock in Hz |
| 17 | 4 | `min_hz` | Lowest available nominal clock in Hz |
| 21 | 4 | `max_hz` | Highest available nominal clock in Hz |
| 25 | 2 | `operation_ms` | Execution deadline and START-triggered cleanup bound in milliseconds |
| 27 | 4 | `counter_resets` | Completed reset count in the current USB session |
| 31 | 4 | `counter_controls` | Best-effort count of control commands that started execution |
| 35 | 4 | `counter_transactions` | Best-effort count of SPI exchanges that reached execution |
| 39 | 4 | `counter_tx_bytes` | Best-effort count of confirmed transmit data bytes |
| 43 | 4 | `counter_rx_bytes` | Best-effort count of confirmed retained receive data bytes |
| 47 | 4 | `counter_faults` | Best-effort count of prepared fault responses |
| 51 | 4 | `counter_discards` | Best-effort count of discarded Output items |
| 55 | 9 | `reserved` | Zero |

At least one SPI mode must be advertised; MSB first is always supported.
`cs_count` is 1 to 8, and bits at or above `cs_count` in `cs_high` are
zero. The physical mapping and polarity of chip-select indices are fixed
by the board. Both half-duplex and full-duplex exchanges are supported.

`max_write`, `max_read`, `max_exchange`, `max_message_size` and
`operation_ms` are positive. `max_exchange` limits total bytes clocked:
`write_count + read_count` for half duplex, or the larger count for full
duplex. Each direction is also subject to its own limit and to message
capacity; both direction maxima need not be usable together. A request
exceeding a limit is rejected before bus activity. Each of `max_write`
and `max_read` is at most `max_exchange`.

`max_message_size` is 14 to 1022 bytes, including capacity for the clock
command. `max_write` is at most
`max_message_size - 11`, and `max_read` is at most
`max_message_size - 10`; these account for the exchange request and
response layouts below.

The clock bounds satisfy `0 < min_hz <= clock_hz <= max_hz`; intermediate
rates need not all be available. The adapter's clock bounds do not
guarantee that an attached target supports those rates. The clock ceiling
and reported rate are nominal: oscillator tolerance and jitter can make
the physical clock faster. Board documentation must state applicable clock
tolerances, and the host or integrator must allow sufficient margin for the
target's electrical limits.

The [INFO snapshot and counter rules](#info-snapshots-and-counters) apply.
The six diagnostic counters are best-effort `u32` values that wrap modulo
2³² and survive a channel reset. `counter_controls` includes clock and
reset commands that start execution, regardless of outcome, but excludes
transfers and commands rejected before execution.

TX counts requested transmit data bytes confirmed clocked; it excludes
fill bytes. RX counts complete requested receive bytes retained for the
response; it excludes discarded bytes. Both exclude HID framing and may
include confirmed progress from failed or superseded exchanges. They do
not prove success or that a response was delivered.

#### SPI timing

At `min_hz`, the maximum permitted number of clocked bytes must fit the
execution deadline. Since both duplex modes are supported, let
`n = min(max_exchange, max_write + max_read)`. The adapter and host check
without overflow:

```text
operation_ms * min_hz >= 8000 * n
```

The adapter must also allow time for select setup and hold, scheduling
and safe cleanup. `min_hz` must satisfy the budget so every committable
rate does. INFO failing the nominal check is invalid. The check is
necessary but does not guarantee success under runtime delays or faults.

### SPI commands

| Command | `cmd` | Purpose and successful response |
| --- | --- | --- |
| SPI exchange | `0x40` | Run one write, read, half-duplex or full-duplex exchange |
| Clock | Unassigned | Change the channel clock; the selected setting has been committed |
| Reset | Unassigned | Reset the channel; the reset has completed |

The [clock and reset messages](#clock-and-reset-messages) use this
channel's stream; their command values remain unassigned.

An exchange uses the [stream message protocol](#stream-message-protocol).
`write_count` requests transmit data bytes, and `read_count` requests
receive data bytes. At least one count must be nonzero. The common
header's `target` field selects the chip select and settings:

| Bits | Meaning |
| ---: | --- |
| 0–7 | Chip-select index, less than `cs_count` |
| 8–9 | SPI mode: `2 * CPOL + CPHA` |
| 10 | Set for LSB first; requires feature bit 0 |
| 11 | Expected chip-select polarity: 1 active-high, 0 active-low |
| 12 | 0 full duplex; 1 half duplex |
| 13–15 | Reserved, zero |

The mode must be advertised and bit 11 must match the selected bit in
`cs_high`; neither setting changes the board's chip-select wiring.
Before asserting the selected chip select, the adapter establishes the
requested CPOL idle level. The chip select remains asserted for the entire
exchange; no extra SCK edges are generated while it is active.

On abort or reset, the adapter stops clocking and deasserts the select as
part of safe cleanup. If it cannot establish that the controller is safe
and all selects are inactive, it inhibits the channel and does not report
a successful exchange or reset. It cannot undo bytes already clocked.

| Message offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 10 | 1 | `fill` | Request only: byte transmitted when the selected operation needs fill |
| 11 | `write_count` | `data` | Request only: bytes to transmit, in order |
| 10 | `read_count` | `data` | Response only: reliable received bytes, in order |

The request is exactly `11 + write_count` bytes, including `fill` even
when no fill is needed. The response is exactly `10 + read_count` bytes.
The adapter checks the advertised [limits](#spi-channel-info) before
starting bus activity. It evaluates `write_count + read_count` in a type
wide enough to represent the sum without overflow.

On success, the exchange has completed and the response reports the
requested write count and exactly the requested number of received bytes,
and echoes `seq`, `cmd` and `target`. An OK confirms the exchange and
select deassertion completed, not that a target was present or accepted
the data.

### SPI response handling

SPI responses follow the [channel stream lifecycle](#channel-stream-lifecycle).
An invalid or unidentifiable response leaves the outcome unknown. SPI
uses the following status values:

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire exchange or control command completed |
| `0x01 MALFORMED` | Reserved bits or message length invalid |
| `0x03 UNKNOWN_COMMAND` | Command not assigned to the channel |
| `0x04 UNSUPPORTED` | Requested capability or setting is not supported |
| `0x05 INVALID` | Chip-select index, counts or control parameter invalid |
| `0x06 LIMIT` | A requested count exceeds its limit |
| `0x08 DUPLICATE` | Last remembered sequence reused |
| `0x0a CONTROLLER_INHIBITED` | Command not started because safe operation is not established |
| `0x13 BUS_TIMEOUT` | Execution cutoff or suspend caused an abort |
| `0x14 BUS_ERROR` | Controller failure during execution |
| `0x15 INTERNAL` | Safe controller state lost; completion unknown and channel inhibited |

Every exchange response echoes `seq`, `cmd` and `target`. A pre-execution
rejection has zero counts and no data. An execution error may return
complete, reliable receive bytes. `read_count` is their exact number.
`write_count` is the number of requested transmit data bytes confirmed
clocked, excluding fill; `0xffff` means unknown active-write progress.
Known counts cannot exceed their requests, and an unused direction has
count zero. For half duplex, returned read data means the write phase
completed, so `write_count` is the full requested write count. These
counts do not establish the target's internal state.

### Write

A write-only exchange supplies transmit bytes; received bytes are discarded.

### Read

A read-only exchange transmits a fill byte while the requested bytes are
clocked in. A successful response contains the received bytes.

### Half duplex

A half-duplex exchange sends `write_count` bytes, then reads `read_count`
bytes under the same chip-select assertion. The total bytes clocked are
`write_count + read_count`. Received bytes from the write phase are discarded;
a fill byte is transmitted during the read phase.

### Full duplex

A full-duplex exchange sends and receives simultaneously, starting at the
same clock. It clocks the larger of `write_count` and `read_count`. If
write data runs out first, a fill byte is transmitted for the remaining
clocks. If the requested read count is smaller, later received bytes are
discarded. A successful response contains exactly the requested number of
received bytes, starting with the first clocked byte.

When fill is needed, the adapter uses the request's `fill` byte. These
duplex modes describe the sequence of byte transfers under one select, not
3-wire SPI.
