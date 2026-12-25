# OpenHIDBus protocol reference

OpenHIDBus Protocol (OHBP) provides a vendor-neutral way for a USB host to
access devices on I²C and SPI buses. It uses USB Human Interface Device
(HID) reports to communicate with an adapter that performs bus transactions
on the host's behalf.

## Overview

OHBP defines a common communication model for discovering bus interfaces,
requesting operations and receiving results. It provides a consistent
framework across supported bus types while preserving the transaction
semantics of each bus.
OHBP is a proposed vendor-neutral protocol, not an official USB standard.

The transport has one OHBP HID interface per adapter. The read-only Device
Identity Feature report identifies the protocol layout and channel counts.
Each advertised I²C or SPI channel has:

- a read-only INFO Feature report for capabilities, limits, clock and state;
- one data report used for both Output requests and Input responses; and
- one independent request/response stream with at most one outstanding
  request.

A host sends a complete request, waits for a complete response, validates
it, and then sends the next request on that channel. Clock and reset are
stream commands rather than separate transport or recovery protocols.
Independent channels may execute concurrently; operations sharing a
controller or physical bus are serialized. I²C and SPI are the only bus
families in the active profile; adding another family requires a new
revision.

**Requirement levels.** MUST and MUST NOT denote absolute requirements.
SHOULD and SHOULD NOT denote recommendations whose omission requires
understood consequences. MAY denotes an optional implementation. These terms
are normative as defined by RFC 2119 and RFC 8174. Imperative prose in the
same section is also binding; in particular, a lowercase `must`, `must not`,
or `may` in this reference must be read as a requirement or prohibition
described by the surrounding context, not as an unreviewed implementation
suggestion.

## Channel stream protocol

The channel stream protocol defines how a host communicates with an
individual bus channel. It carries requests for bus operations and channel
control, together with their responses. Communication is transaction-based:
under normal operation, the host waits for a complete, validated response
before sending the next request on that channel. Each channel has independent
stream state, allowing operations on independent controllers to proceed
concurrently. I²C and SPI share this communication model, while each defines
its own commands and bus behavior. They are the bus types supported by this
profile; the model can be extended to other bus types in future revisions.

This is a draft wire contract. Its Device Identity signature and protocol
version remain unassigned. Hosts and adapters must not claim interoperability
until those values are assigned and matching conformance evidence is available.

### Transport

Requests use HID Output reports; responses use HID Input reports. Each
channel uses the same data report ID in both directions. A data report is
64 bytes, including its report ID; a message may span multiple reports.

All channels share one interrupt OUT endpoint and one interrupt IN
endpoint. Feature reports use the USB control endpoint. The HID transport
must preserve report boundaries and per-channel ordering, or report that it
cannot. The adapter must process each channel's Output frames in USB receipt
order; host write completion does not prove the adapter has processed them.

An Input response frame is ready when its contents are final and any
preceding frame of the same response has completed. While a frame remains
ready, no other single channel may send more than one frame before it.
A channel without a ready frame must not block other channels.

If the USB session remains active and unsuspended, the Input endpoint is
not halted, no persistent USB transfer errors occur, and the host continues
reading, a continuously ready frame must eventually be sent. This guarantees
progress, not a delivery-time bound.

### USB HID binding

The bindings in this section use the OHBP interface identified by the HID
descriptor. A host MUST NOT send any OHBP Output or Feature request before
descriptor discovery establishes enough OHBP interface structure to permit
the Identity-only read. The descriptor and report pairing are then checked
against the read-only Device Identity report. The normal discovery sequence
is: descriptor match, Identity read, signature and count validation, channel
INFO validation, then Output or channel control.

An implementation MUST provide one top-level Application collection for the
OHBP interface, one interrupt OUT endpoint and one interrupt IN endpoint for
data reports, and the USB default control endpoint for Feature reports.
Interrupt Output reports carry request fragments; interrupt Input reports carry
response fragments. Only the interrupt data paths may be used to submit,
carry or deliver stream frames. `GET_REPORT(Input)` and `SET_REPORT(Output)`
are outside the stream transport and MUST be stalled; accepting either would
create a second report path and could duplicate or reorder stream traffic.

Feature report `0x01` and every channel INFO report are read-only:
`SET_REPORT(Feature)` for these reports MUST stall without changing channel
state or starting bus work. `GET_REPORT(Feature)` with `wLength < 64` MUST
stall. For `wLength >= 64`, an advertised report MUST return exactly 64 bytes;
if `wLength > 64`, USB framing may require a zero-length packet. Any Feature
request for an unadvertised report ID MUST stall. Feature reads are snapshots
and MUST NOT change a channel deadline, sequence history, counter or bus state.
`SET_REPORT(Feature)` MUST stall unless it carries exactly 64 bytes and its
report-ID byte matches the Feature report selected by `wValue`.

`SET_IDLE`, `GET_IDLE` and `SET_PROTOCOL` do not alter any OHBP state. An
adapter MAY stall these requests. The host MUST NOT depend on them for message
delivery or protocol negotiation. A stalled class request does not end a USB
session.

The HID report template, Usage Page and Usage values, report sizes and
descriptor consistency rules remain binding from the active OHBP HID binding
until this profile assigns a different revision. A peer that implements this
reference profile MUST use the revised 64-byte layouts and MUST NOT translate
wire formats automatically.

The binding inherited from the active profile is:

- full- or high-speed operation;
- a shared interrupt OUT and interrupt IN endpoint;
- `wMaxPacketSize` 64 for each interrupt endpoint;
- Usage Page `0xFF4F`, Application Usage `0x4842`;
- `Report Size` 8 and `Report Count` 63, excluding the report ID;
- request usage `0x02`, response usage `0x03`, Identity usage `0x04`,
  I²C INFO usage `0x05`, and SPI INFO usage `0x06`;
- the control endpoint for Feature reports; and
- the report ID and channel allocation in this document.

Unless a revised profile states otherwise, hosts and adapters MUST NOT
invent different descriptor combinations or data-report packet sizes.

An endpoint halt is a transport fault, not a channel reset or a bus recovery
operation. On halt:

1. the host MUST stop sending Output on every channel;
2. the host MUST discard all partial Input messages and treat unresolved
   requests as completion unknown;
3. the adapter MUST discard undelivered responses and partial frames for
   the affected endpoint and must not replay a prior response in a later
   session; and
4. the host MUST establish a usable transport boundary and exclude stale
   traffic before reuse.

An adapter MUST NOT halt an interrupt endpoint solely because of report
content, report length, reserved flags, an unadvertised report ID or a
message-payload validation failure. Those conditions are discarded or rejected
by the corresponding stream rules. Endpoint halt is reserved for an
unrecoverable endpoint, DMA or packet-transfer fault affecting the shared
endpoint.

Clearing an endpoint halt does not by itself establish that boundary. The
host must perform the required ownership and session reconnection procedure.

### HID message framing

Requests and responses use the same frame format. A message is carried in
one or more frames and reassembled separately for each channel and
direction.

![A sender divides a message into HID frames, and the receiver reassembles the complete message before passing it to the channel stream protocol.](../diagrams/hid-message-flow.svg)

#### Frames

Each HID data report carries one frame. A frame consists of the report ID,
a three-byte header and a 60-byte fragment area:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | Identifies the channel; the same ID is used for Output and Input |
| 1 | 1 | `frame_flags` | Bit 0: START; bit 1: END; bits 2–7: reserved and zero |
| 2 | 1 | `fragment_index` | Zero for the first frame; increases by one for each continuation |
| 3 | 1 | `fragment_length` | Number of message bytes in `fragment_data`, 1 to 60 |
| 4 | 60 | `fragment_data` | Message fragment followed by unused bytes |

Report offsets include the report ID. Message offsets exclude the report ID
and frame header.

START marks the first frame of a message; END marks the last. A message
contained in one frame sets both flags. Each non-final frame carries 60
message bytes, and the final frame carries 1 to 60.

Only the first `fragment_length` bytes of `fragment_data` belong to the
message. The receiver ignores the remaining bytes. Senders must initialize
the entire report and must not expose stale or sensitive data in unused
bytes.

Messages must not interleave on the same channel and direction. Frames from
different channels may interleave.

##### Examples

The following examples show a 35-byte message in one frame and a 130-byte
message in three frames. The channel must support the illustrated message
size.

![One 64-byte report with the channel ID, header 03 00 23, 35 message bytes and 25 unused bytes.](../diagrams/hid-single-frame-example.svg)

![Three 64-byte reports with the same channel ID: the first has header 01 00 3c and 60 message bytes; the second has header 00 01 3c and 60 message bytes; the third has header 02 02 0a, 10 message bytes and 50 unused bytes.](../diagrams/hid-three-frame-example.svg)

#### Frame validation

Before parsing a frame, the receiver checks that the report is 64 bytes,
including the report ID, and that the ID identifies an advertised channel's
data report. A HID backend may represent the ID separately.

The adapter discards a wrong-length Output report or one with an
unadvertised data ID. It does not change a partial message or start or abort
bus work. The host discards such an Input report. If it identifies an
advertised channel, it also discards that channel's partial Input message
and stops Output on that channel, reporting the failure and any unknown
completion as described in the [transport failure rules](#channel-stream-lifecycle).
If it cannot identify the affected channel, it stops Output on the interface,
discards all partial Input messages and reports the failure and every
unresolved request as completion unknown. It must not accept later Input
as resolving those requests or replay them automatically. Reuse requires
external intervention that establishes a usable interface and excludes
stale traffic.

A frame is invalid if:

- Reserved flag bits are set.
- `fragment_length` is zero or greater than 60.
- A non-final frame carries fewer than 60 message bytes.
- START is set without index 0, or index 0 appears without START.

#### Message reassembly

The receiver reassembles frames in index order and delivers a message only
after accepting its END frame. The [busy-channel rule](#request-and-response)
applies before reassembly of Output reports. For each channel and direction:

1. A valid Output START within capacity begins a message, replacing any
   partial request. A valid Input START replacing a partial response is a
   transport failure: the receiver discards the offending frame and the
   existing partial response. The outstanding request becomes completion
   unknown.
2. A continuation is accepted only when a partial message exists and its
   index is one greater than the preceding index. A continuation without a
   partial message is discarded.
3. An invalid frame, a continuation with a repeated, skipped or out-of-order
   index, or a fragment exceeding `max_message_size` discards both the
   offending frame and any partial message. An invalid START does not start
   a replacement. After a discard, only a valid START within capacity can
   begin a new message.

An Input frame received while no request is outstanding is a transport
failure even if it is only a START or continuation. The receiver must discard
the offending frame and stop Output on that channel; it must not retain an
unsolicited partial message for later correlation.

[Report validation](#frame-validation) precedes reassembly.
`max_message_size` limits message bytes, excluding report IDs and frame
headers. Reaching that limit without END discards the partial message. This
profile permits at most 1022 message bytes in at most 18 frames.
The 1022-byte ceiling is a profile choice; it preserves bounded assembly
state and the 60-byte fragment format while keeping the I²C and SPI request
and response layouts within the profile.

There is no assembly timer. A partial message remains until completed,
replaced, discarded under the validation or reassembly rules, or cleared by
a USB session end. A host's own wait can still time out; the host may then
discard its local partial Input message and handle the request as a missing
response.

START affects message reassembly only; it does not abort an active
transaction. When an Input frame is discarded under these reassembly rules,
the host stops Output on that channel and reports the failure and any
unknown completion, as described in the
[transport failure rules](#channel-stream-lifecycle).

### Stream message protocol

The stream message uses a common envelope followed by
command-specific fields and data. It is carried inside the reassembled
message, not in the HID frame header. Offsets exclude the report ID and
frame headers. Multi-byte integers are unsigned little-endian.

| Message offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 2 | `seq` | Nonzero transaction sequence, echoed in the response |
| 2 | 1 | `cmd` | Request command, echoed in the response |
| 3 | 1 | `status` | Response result; sender writes zero in a request and adapter ignores it |
| 4 | 2 | `write_count` | Requested write bytes for a transfer; response meaning is command-specific |
| 6 | 2 | `read_count` | Requested read bytes for a transfer; in a transfer response, the number of returned data bytes |
| 8 | 2 | `target` | Channel-specific target or settings; ignored when not needed |
| 10 | Variable | Command-specific fields and data | Defined by the channel and command |

For a transfer response, `read_count` is the exact length of its data,
including on an error. Returned data must be a contiguous prefix of the
requested receive sequence defined by the channel and command, starting
with its first byte; bytes after a gap must not be returned. Return only
complete, reliable bytes; if the first byte is not reliable, return no
data and set `read_count` to zero. A zero count does not prove that no bus
activity occurred. A response `write_count` reports confirmed write progress
or an explicitly defined unknown value; its exact meaning depends on the
command.

The channel and command define the meaning of `target`. Commands that do
not need it ignore its request value for execution; the sender may use any
value. Every response echoes `target`; see the
[channel stream lifecycle](#channel-stream-lifecycle). Other response requirements are command-specific. Clock and reset use the
same channel stream with command values assigned by each channel family.

For a clock or reset response, a host MUST treat an echoed `target` that
differs from the request as a transport failure. The target does not affect
clock or reset execution and has no inferred meaning beyond its echoed value.

### Request and response

Requests use Output messages; responses use Input messages on the same
channel data report ID. Messages may span multiple frames. The adapter
does not initiate messages or send unsolicited events.

![Normal channel request and response: the host sends an Output request, the adapter processes it and returns an Input response, and the host validates it before sending the next request.](../diagrams/channel-request-response.svg)

A channel handles one request at a time. The host sends another request only
after validating the complete response; transaction execution is never
pipelined or queued. Channels have independent state and can execute
concurrently, except that operations sharing a controller or physical bus
are serialized. A physical bus is not exposed as multiple channel aliases.

A channel is busy from delivery of a complete request until it is discarded,
its final response frame completes USB transmission, or the USB session
ends. While busy, the adapter discards Output reports without response or
later execution. A conforming host cannot send the next request until it
has reassembled and validated the complete response.

The channel becomes eligible for the next request after the host validates
the complete response and observes that the final response frame completed
USB transmission. An adapter's USB controller completion of the final
response frame clears the channel busy state before a later USB Output
report is evaluated. A firmware scheduling delay between USB transmission
completion and software busy-state clearing must not cause the next valid
request to be discarded. A host must not send that request earlier.

### Channel stream lifecycle

The diagram summarizes uninterrupted processing of a complete request.
Ordering and transport failures are described below.

![Channel stream lifecycle: a complete request is discarded, rejected or executed; the host checks any response before sending another request.](../diagrams/channel-stream-lifecycle.svg)

The host matches the response's channel, `seq` and `cmd` to the request
and validates its status, fields and data. A successful response confirms
the command's defined work completed before the response was sent; sending
a request alone does not. An error may contain reliable partial transfer
data, and a rejection does not imply bus work began.

The host receives no response while no request is outstanding. A complete
response with the wrong `seq` or `cmd`, or a response received with no
outstanding request, is a transport failure. A complete Input message
shorter than the 10-byte common header is also a transport failure; the host
must not correlate fields from its partial header. For any transport failure,
the host stops sending on that channel and treats the outstanding outcome
as unknown, if any.

The following status values are common to every channel:

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Command completed successfully |
| `0x01 MALFORMED` | Message length or reserved field invalid |
| `0x03 UNKNOWN_COMMAND` | Command is not assigned to the channel |
| `0x04 UNSUPPORTED` | Requested capability or setting is not supported |
| `0x05 INVALID` | Command parameter or combination is invalid |
| `0x06 LIMIT` | Requested count exceeds an advertised limit |
| `0x08 DUPLICATE` | Last remembered sequence reused |
| `0x0a CONTROLLER_INHIBITED` | Command did not start because safe operation is not established |
| `0x13 BUS_TIMEOUT` | Operation deadline, including suspended time, expired before completion |
| `0x14 BUS_ERROR` | Controller or command failure after execution began |
| `0x15 INTERNAL` | Safe state cannot be established; completion is unknown and the channel is inhibited |

A status is valid only when it is assigned as a common status or assigned for
the receiving channel family, and it is applicable to the command and
operation phase represented by the response. A family-specific status used by another
command or operation phase is a protocol error. I²C address and data faults
cannot describe clock or reset; SPI has no bus-specific status.

The normative command applicability rules are:

| Command | I²C response | SPI response |
| --- | --- | --- |
| Transfer or exchange | Common statuses plus `BUS_BUSY`, `ADDRESS_NACK`, `DATA_NACK`, `ARBITRATION_LOST` | Common statuses only |
| Clock | Common statuses only | Common statuses only |
| Reset | Common statuses only | Common statuses only |

The host validates status applicability after matching `seq` and `cmd`.
An invalid status or status applicability is a transport failure: stop Output
on the channel and treat the outstanding outcome as unknown.

A valid `INTERNAL` response is different from a transport failure. It confirms
that the response frame was correlated successfully and that the channel is
inhibited. The host must not replay the failed operation or issue another
transfer or clock probe. It may send a channel reset command over the intact
stream if the reset rules permit safe reset recovery. A missing, corrupt,
wrong-sequence or wrong-command response remains a transport failure and
requires stale-traffic fencing before any reuse.

**Request validation order.** Incomplete messages are not delivered to
stream processing; see [message reassembly](#message-reassembly). After
reassembly, process the first applicable condition:

1. Discard a message shorter than the common header or with `seq` zero,
   without execution or response.
2. Reject a remembered sequence with `DUPLICATE`.
3. Reject an unassigned command with `UNKNOWN_COMMAND`.
4. Reject an invalid command-specific length or reserved field with `MALFORMED`.
5. Reject an invalid target, count combination or command parameter with
   `INVALID`.
6. Reject an unsupported capability or setting with `UNSUPPORTED`.
7. Reject a count exceeding an advertised limit with `LIMIT`.
8. Reject an inhibited channel with `CONTROLLER_INHIBITED`, except that
   the channel's reset definition may permit a safe reset attempt.
9. Execute the command, including command-specific precondition checks.

After acquiring serialization for a controller or physical bus, the adapter
MUST re-check channel inhibition and shared-resource safety before controller
setup or bus activity. If the shared resource became unsafe during the wait,
the request is rejected as `CONTROLLER_INHIBITED` with zero counts. This
re-check is excepted only for a reset that the reset rules permit to establish
safe operation.

Pre-execution rejections return zero counts and contain no command data.
Neither these checks nor a framing discard starts bus work; a framing
discard produces no response.

**Duplicate sequences.** A primary response is any response to a request
other than `DUPLICATE`, including a pre-execution rejection. Each channel
remembers the `seq` of the last request for which it prepared a primary
response, regardless of status or delivery. A `DUPLICATE` response neither
changes that value nor replays the earlier response. A channel reset updates
the remembered sequence through its normal primary response, as every other
command does. A new USB session clears it. This
applies to controls and transfers; it is not general deduplication and does
not permit automatic retries. If a host receives `DUPLICATE`, the rejected
request did not execute; it must not be replayed automatically, but the host
may send a new request with a different `seq`.

**Output ordering failure.** If the adapter cannot maintain Output order, it must inhibit the channel,
attempt to abort active work and prevent further execution. Inhibition does
not prove hardware has stopped. It must send an error response when an
existing status and valid progress counts permit one consistent with any
response frames already sent. Use `INTERNAL` if a safe controller state
cannot be established. If no applicable status or valid response is
available, the host may receive no complete response.

If channels share a controller or physical bus and that resource becomes
unsafe, all channels that depend on the resource must inhibit execution.
The adapter must not start work on an idle dependent channel merely because
its own stream was not the one that failed. Channels not dependent on the
unsafe resource remain independent.
Each dependent channel publishes state 1; reset may be attempted only
according to that channel's reset rules. A reset of one channel does not
claim that an unrelated channel sharing the resource is safe; a reset may
restore the shared resource only after the adapter establishes that state
for every dependent channel.

**Transport failures.** A missing or invalid response can leave the outcome unknown. The host stops
sending on the affected channel, reports the failure and any unknown
completion, and must not automatically replay the operation. Reset or
reconnect neither undoes bus effects nor establishes the earlier outcome.
The host may resume only after external intervention establishes a usable
channel and excludes stale traffic.

The host validates a complete response in this order:

1. identify the channel and confirm a currently outstanding request;
2. verify that the message has at least 10 bytes, then match `seq` and `cmd`;
3. validate status assignment and command applicability;
4. validate target echo and the status-dependent, command-specific length;
5. validate command-specific response fields;
6. validate count combinations and count consistency; and
7. validate returned data length and contiguous receive-prefix semantics.

Failed Output transmission has the following host-visible interpretations:

- reliable evidence that no Output frame was submitted may leave local
  rejection or transmission known not to have started;
- uncertain END-frame delivery or adapter processing leaves completion
  unknown and prohibits automatic replay;
- a response already received and validated is correlated normally; and
- uncertainty must never be converted into evidence that no bus effect
  occurred.

If no frame was submitted, the host may keep the channel stream usable
without replay. If even the END frame is uncertain, the operation remains
completion unknown and the host must stop that channel until it establishes
a new USB session or another usable, stale-traffic-exclusive boundary.
If one or more non-END frames were confirmed submitted but the host has
confirmed that no END frame or queued continuation was submitted, the host
may discard its partial message and send a new START for a new request.
No bus work is known to have started, and the host must not reuse stale
frame assembly state.
The host MUST then discard all partial messages and unresolved responses
and MUST NOT replay the operation automatically.

The host must not reuse a sequence while stale traffic could be mistaken
for the new transaction, including across sequence wrap or ownership or
session changes. If stale traffic cannot be excluded, it must not use the
channel. A confirmed new USB session plus a complete flush of old Input
traffic establishes a stale-traffic-exclusion boundary. It does not prove
that earlier bus effects were absent or rolled back.
When the stream remains synchronized and every request received a valid
response, sequence wrapping from `0xffff` to `0x0001` is normal; the host
must skip `0x0000` and must not immediately repeat the last used sequence.

## Channel timing and USB lifecycle

### Request deadline

For a complete request, `operation_ms` bounds the time from acceptance of
its END frame until the response is ready or the request is discarded.
It includes validation, resource waits, execution and cleanup, but excludes
USB delivery. Operation deadline time includes suspended time. The host uses
a finite wait independent of `operation_ms`. The host wait SHOULD cover at
least `operation_ms` plus a USB delivery allowance; the host must not shorten
the wait merely because the adapter may suspend.

`response ready` means that the complete logical response is prepared and
retained with valid sequence and status. An individual frame becomes
transport-ready after preceding frames of the same response complete.
`response delivered` means the final frame completed USB transmission.
The operation deadline applies to response preparation, not delivery.

If serialization expires before command execution, return `BUS_TIMEOUT`
with zero progress. If an active command is cut off, return `BUS_TIMEOUT`
after safe cleanup; if safety cannot be established, return `INTERNAL` and
inhibit the channel.

The adapter must reserve deadline budget for abort detection, safe cleanup
and response preparation. It must not begin cleanup only at the final instant
of `operation_ms` if that would make the response late. A response prepared
at or before the deadline may remain buffered for delivery after it.

For I²C only, acquisition after command execution begins but before START
returns `BUS_BUSY` if the cutoff is reached and the adapter can safely cancel
the acquisition. This is I²C-specific bus work, not the cross-channel
serialization wait. SPI uses `BUS_TIMEOUT` until it attempts to assert
select. See the channel-specific response rules.

### Ownership and reconnection

After an ownership change or USB session change, the owner must establish
exclusive channel ownership, fence earlier Output and exclude stale Input
before reuse. The backend must not carry reports across USB sessions.
A channel reset is an ordinary channel command; it does not establish this
boundary. Unresolved operations remain completion unknown and are never
replayed automatically. If the boundary cannot be established, the host
must not use the channel.

### USB session events

Every accepted `SET_CONFIGURATION` ends the session, including selection of
the current configuration. A USB reset and every accepted `SET_INTERFACE`
affecting this interface also end it, including selection of the current
alternate setting; a stalled request does not.

When a session ends or the powered adapter detects detach, it:

1. Aborts active work and attempts safe bus cleanup.
2. Invalidates pending work and discards prepared, queued or partially
   transmitted responses, partial frames and sequence history.
3. Prevents late completion or earlier Output from affecting the next session.
4. Restores power-up channel state, inhibiting any channel whose safety
   cannot be established.

The host stops Output, treats unresolved operations as completion unknown
and rediscovers before reuse. An uncertain `SET_INTERFACE` or
`SET_CONFIGURATION` result requires a new session. Product documentation
must describe pin behavior during power loss or unpowered states; the host
must not infer bus completion.

When either side observes a USB reset, its new session begins only after it
has completed the applicable cleanup and invalidation. Work from the
previous session must never cross that boundary.

At every USB session boundary, including USB reset, accepted
`SET_INTERFACE`, accepted `SET_CONFIGURATION`, disconnect and board reset,
all channel counters, sequence history and partial frames are cleared.
Channel counters do not survive a USB session. Adapter power loss also clears
them. Channel reset does not clear counters.

Suspend and resume preserve the session and framing state. The adapter may
finish active work only while the real-time `operation_ms` deadline remains;
otherwise it MUST abort and attempt safe cleanup. Time elapsed during
suspend counts toward the deadline. Resume does not reset or extend an
operation's deadline.

Suspend status selection follows the operation phase:

| Interrupted phase | Safe abort status |
| --- | --- |
| Cross-channel serialization wait | `BUS_TIMEOUT` |
| I²C bus acquisition after execution began and before START | `BUS_BUSY` |
| I²C transfer after START | `BUS_TIMEOUT` |
| SPI exchange, including select preparation or assertion | `BUS_TIMEOUT` |
| Clock or reset command | `BUS_TIMEOUT` |
| Safety cannot be established | `INTERNAL` and inhibit |

If it cannot establish safety, it inhibits the channel and sends
`INTERNAL` if the response can be retained reliably; normal
[response correlation](#channel-stream-lifecycle) still applies. If it
cannot retain the response, the operation remains completion unknown and
the host must observe a USB reset or disconnect before reuse. A session end
discards any prepared response. Reset cleanup and controller
reinitialization must complete within the operation deadline, including
time elapsed during suspend.

A ready response is outside the operation deadline: it remains buffered
until resume or is discarded if the session ends. Host timeouts remain
independent and never authorize replay. If protocol state is lost during
suspend, the adapter MUST force disconnect or otherwise establish a confirmed
new USB session before accepting more requests.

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

Every report ID not assigned in this table is reserved. A host must not infer
a channel or family from an unassigned report ID, and an adapter must not
accept or emit frames with one.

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

The stream also differs: OHBP 0.2 requires zero frame padding and uses
Feature writes for clock and reset, while this reference ignores unused
fragment bytes and uses stream commands. Peers must use matching, assigned
profiles; no version negotiation or automatic translation is defined.

Feature report `0x01` gives the protocol version, adapter identity,
firmware version and the number of channels of each family. Read it as
the USB Feature access rules in this reference. It is a 64-byte read-only
Feature report: one report ID byte followed by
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
* Hosts MUST NOT select features, behavior or compatibility from these
  names; capabilities come only from channel INFO.

An adapter can expose a unit identifier through its USB serial number.
Serial numbers may be unavailable or duplicated and do not authenticate
the adapter. If selection is ambiguous, the host requires the user to
select a device explicitly rather than relying on a missing or duplicated
serial number.

**`protocol_version`** is one octet identifying the protocol version the
device implements. There is no protocol minor field. The version value
remains to be assigned; a host uses only a matching version. There is no
version negotiation.

**`firmware_major`**, **`firmware_minor`** and **`firmware_patch`** are
separate octets: `01 02 03` denotes 1.2.3, while `00 00 00` means
unavailable. Together they are diagnostic only, never a compatibility or
feature test.

**`i2c_count`** and **`spi_count`** are each 0..16; they determine the
[report IDs](#report-id-allocation) in use.

* Channel numbers are dense from zero within each family.
* An adapter MAY have zero channels of either family but MUST have at
  least one channel in total.
* The counts and the physical bus behind each channel number MUST stay
  stable across reconnects while the adapter configuration is unchanged.

**Reserved bytes.** Devices MUST send them as zero. How future versions
may assign them remains to be determined.

**Discovery and versioning.** Passive descriptor discovery MUST establish
the revised OHBP Application collection and report pairing before reading
Device Identity. Identity signature, protocol version and channel counts
must agree with the descriptor and supported revision. Names and firmware
versions do not establish compatibility.

A wire-incompatible revision gets a new protocol version. Compatible
additions may reserve or define report ranges only when a matching
versioning rule is assigned. No implicit compatibility is inferred from a
version number. An unsupported version is rejected; no automatic
fallback or field translation is defined.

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
| 16 | 2 | `operation_ms` | Request deadline in milliseconds |
| 18 | 4 | `counter_resets` | Completed reset count in the current USB session |
| 22 | 4 | `counter_controls` | Best-effort count of control commands that started execution |
| 26 | 4 | `counter_transactions` | Best-effort count of I²C transfers that reached execution |
| 30 | 4 | `counter_tx_bytes` | Best-effort count of confirmed I²C write data bytes |
| 34 | 4 | `counter_rx_bytes` | Best-effort count of confirmed I²C read data bytes |
| 38 | 4 | `counter_faults` | Best-effort count of prepared fault responses |
| 42 | 4 | `counter_discards` | Best-effort count of discarded Output items |
| 46 | 18 | `reserved` | Zero |

The INFO report is read-only; the adapter stalls `SET_REPORT` without
changing the channel or starting bus work. Each read is one coherent
snapshot of clock, state and counters. Capabilities and limits remain fixed
during a USB session. The host validates the complete report before use.

The counters are best-effort and do not prove an operation's outcome.
`counter_resets` counts successful resets, saturates at `0xffffffff` and
is cleared by a new USB session. `counter_controls`, `counter_transactions`,
`counter_tx_bytes`, `counter_rx_bytes`, `counter_faults` and
`counter_discards` wrap modulo 2³² and survive channel reset. `counter_controls`
counts clock and reset commands that start execution, regardless of outcome,
but excludes transfers and commands rejected before execution.
`counter_transactions` counts transfers
whose controller attempts START; a request that ends in `BUS_BUSY` before
START does not increment it. `counter_faults` counts prepared primary fault
responses for statuses `0x10..0x15`, including responses not delivered.
This includes address NACK and data NACK faults, but not pre-execution
rejections or `BUS_BUSY` before START.
It also counts a prepared `BUS_TIMEOUT` for cross-channel serialization
wait or an execution cutoff, and a prepared `INTERNAL` or `BUS_ERROR`
execution fault. Clock and reset faults are included; it does not count
pre-execution rejections.
`counter_discards` counts identifiable discarded Output reports, frames
and messages; each item is counted once. If one invalid frame also discards
a partial message, the frame and message count separately. Requests
answered with an error response are not discarded messages.

Seven-bit addressing, write and read are mandatory. The capabilities also
combine with bit 0 to enable ten-bit write-read or probing.

INFO does not enumerate the clock rates a channel accepts. The stream
clock command requests an exact rate; support for every rate in the
allowed range must not be assumed.

**Limits and state.** `max_write` and `max_read` are positive and each
fits within `max_message_size - 10`; the message limit is 14 to 1022 bytes,
including capacity for the clock command.
`operation_ms` is nonzero, `clock_hz` is 1 to 1,000,000, and a nonzero
`stretch_ms` cannot exceed `operation_ms`. An operational channel does not
guarantee that the bus is available or a target is present.

TX counts acknowledged I²C write data bytes; RX counts complete read data
bytes, including the final byte when the controller sends NACK. Both exclude
address and HID framing bytes. They may include confirmed progress from
failed operations, but never estimated progress.

A separate byte-counter proposal appears in the
[specification](../../spec/openhidbus-protocol.md#unassigned-profile-proposal-i²c-info-and-byte-counters);
its layout differs from this draft.

#### I²C timing

The current clock and every accepted clock setting must allow each
supported maximum transfer to fit the execution deadline. For write and
read, check their respective maxima; also check both maxima together when
write-read is supported. Evaluate each check without overflow:

```text
operation_ms * clock_hz >=
    1000 * (9 * (write_count + read_count + address_bytes) + conditions)
```

`address_bytes` and `conditions` come from the transfer's
[address sequence](#target-address). An accepted clock must also leave
time for controller scheduling and safe cleanup.
An unsupported or budget-incompatible request returns `UNSUPPORTED` without
changing the clock. A host rejects INFO whose current clock fails these
checks and must not probe rates while an earlier outcome is unknown.

The nominal check does not guarantee success under clock stretching,
bus contention or other runtime delays. For nonzero `stretch_ms`, measure
a stretch while the controller requests SCL high but observes it low. In
the absence of an earlier operation cutoff, tolerate a stretch up to
`stretch_ms` and abort one exceeding
`stretch_ms + 1 + floor(stretch_ms / 8)` milliseconds. Evaluate this
bound without overflow. A zero value disables the
per-stretch timeout, not the overall execution deadline.

Nominal I²C clocks and stretch timings are controller timing values, not
claims about oscillator accuracy or target electrical compliance. Board
documentation must state applicable tolerances and integrators must allow
margin for target limits. A stretch duration greater than `stretch_ms` and
at or below `stretch_ms + 1 + floor(stretch_ms / 8)` is implementation
tolerance: an adapter may continue or abort at this value, but must not
report a stretch fault before `stretch_ms`. A duration above the upper
bound MUST abort as a stretch limit unless the overall operation cutoff
occurs first.

### I²C commands

| Command | `cmd` | Purpose and successful response |
| --- | --- | --- |
| I²C transfer | `0x20` | Run one I²C transaction; the requested bus operation has completed |
| Clock | `0x21` | Change the channel clock; the selected setting has been committed |
| Reset | `0x22` | Reset the channel; the reset has completed |

Command values are independent of HID report IDs.

#### I²C clock and reset

Clock uses `cmd 0x21` and reset uses `cmd 0x22`; both use the common message
header. Their requests and responses set both counts to zero and ignore
`target` for execution. Every response echoes `target` unchanged. A nonzero
request count is `MALFORMED`.

A clock request carries one little-endian `u32` Hz value. It requests an
exact supported rate from 1 through 1,000,000 Hz; an unsupported or
budget-incompatible value returns `UNSUPPORTED`, and zero or a value above
1,000,000 is `INVALID`. The request is exactly 14 message bytes. An OK
response is exactly 14 bytes and carries the committed nominal rate; an
error response is exactly 10 bytes. Pre-execution rejection does not
change the clock. After an execution failure, the host must confirm the
rate through INFO before relying on it.
An I²C OK clock response must carry exactly the requested Hz value.
When a clock command starts execution, `counter_controls` increments
regardless of final status or whether the response is delivered.

A reset request and response are exactly 10 message bytes with no command
data. Reset restores and verifies the last committed clock, then establishes
the I²C safe state. It is an ordinary request and cannot interrupt active
work. It does not issue STOP after arbitration loss or promise to free a
target-held bus. State is 2 while resetting. Success publishes state 0 and
the incremented `counter_resets` before OK; failure publishes state 1
before its error response. Success confirms safe cleanup, not rollback or
target reset.
A started reset increments `counter_controls` regardless of final status
or whether the response is delivered.

An execution cutoff returns `BUS_TIMEOUT` if safe cleanup succeeds;
another execution failure with safe cleanup returns `BUS_ERROR`. Failure to
establish safety returns `INTERNAL` and inhibits the channel. Reset cannot
report success unless the last committed clock is restored and verified.
On every started reset execution, the host must confirm an OK result and
counter state through INFO. An execution failure, including an inability to
restore the clock, MUST publish state 1 unless the channel is already
inhibited.

While inhibited, transfers and clock changes do not execute. Reset may be
attempted only when safe operation can be established; otherwise the
channel remains inhibited and external intervention may be necessary.

### I²C transfer details

An I²C transfer uses the [stream message protocol](#stream-message-protocol)
and the [I²C transfer command](#i²c-commands). The header's `target` field
contains the address, which is echoed in the response. The transfer data
follows the common header:

| Message offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 10 | Variable | `data` | Request: exactly `write_count` bytes; response: exactly `read_count` reliable received bytes |

The fixed I²C transfer header is 10 bytes. A pre-execution rejection has
zero counts and no data. Responses may include reliable partial data even
on an error.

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
be `0x000..0x3ff`. Nonzero reserved bits are `MALFORMED`; a seven-bit value
outside its range is `INVALID`.

The sender does not encode the R/W bit. The receiver forms the bus address:
seven-bit phases send `(address << 1) | direction`; ten-bit writes send
`11110 A9 A8 0` followed by `A7..A0`. A standalone ten-bit read sends
that write address, then a repeated START and `11110 A9 A8 1`. In a
ten-bit write-read, the read address after the repeated START is only
`11110 A9 A8 1`; the low address byte is not repeated.

For timing, a seven-bit transfer uses one address byte per phase and 2
conditions for write or read, or 3 for write-read. A ten-bit transfer uses
2 address bytes for write and 3 for read or write-read, with 2 conditions
for write and 3 for read or write-read.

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
An address probe ACKed successfully returns `OK` with zero write and read
counts and no data.

The address-probe deadline uses the same address sequence calculation as a
write of zero data: seven-bit probes use one address byte and two conditions;
ten-bit probes use two address bytes and two conditions.

OK requires all address and write bytes to be ACKed, all read bytes to be
received, the controller to ACK every read byte except the last and NACK
the last when applicable, and STOP to complete without an unresolved
controller error. An OK response contains exactly the requested read bytes.
It does not mean the target has finished internal work, such as an EEPROM
write cycle.

### I²C response handling

I²C responses follow the [channel stream lifecycle](#channel-stream-lifecycle)
and use its common statuses. The table below adds the I²C-only status and
qualifies common status `BUS_TIMEOUT`:

| Status | Meaning |
| --- | --- |
| `0x07 BUS_BUSY` | Bus unavailable before START |
| `0x10 ADDRESS_NACK` | Address phase rejected |
| `0x11 DATA_NACK` | Write data byte rejected |
| `0x12 ARBITRATION_LOST` | Bus ownership lost |
| `0x13 BUS_TIMEOUT` | Stretch limit or abort cutoff reached, or suspend caused an abort |

`BUS_BUSY`, `ADDRESS_NACK`, `DATA_NACK` and `ARBITRATION_LOST` are assigned
only to I²C. `BUS_TIMEOUT` keeps its common meaning with the bus-specific
qualifications in this table.

If bus acquisition reaches the operation cutoff before START, return
`BUS_BUSY` with zero counts when safe cleanup succeeds, not `BUS_TIMEOUT`.
The same applies when suspend forces an abort during acquisition.
After START, an execution cutoff or suspend abort returns `BUS_TIMEOUT`
when cleanup succeeds. If safe cleanup cannot be established, return
`INTERNAL` and inhibit the channel instead.

The I²C safe state is established only if the controller has no active
transfer, no pending controller-generated clock or completion, and no prior
transfer may resume completion after the response is prepared. Releasing bus
drives or stopping SCL alone is insufficient if late completion can continue.
When safe cleanup is complete, both SDA and SCL must be released or their
board-documented released state must be established; an adapter must not
leave either line actively driven by the controller.
A successful reset means this state was established, not that the physical
bus is guaranteed idle or that an external target is not holding SDA low.

**Transfer counts and data**

- `OK` returns `write_count = w`, `read_count = r` and exactly `r` read bytes.
- Pre-execution rejections (`0x01`, `0x03`, `0x04`, `0x05`, `0x06`,
  `0x08`, `0x0a`) return zero
  counts and no data. Errors `0x10..0x15` may return reliable partial data.
- `write_count` includes only ACKed write data bytes. For an active write
  on `0x10..0x15`, `0xffff` means unknown write progress.
- `BUS_BUSY` is an execution-phase acquisition failure, not a pre-execution
  rejection. It returns zero write and read counts and no data.
- `read_count` is the length of the returned reliable data, never an
  unknown-progress marker. Known counts cannot exceed the request; an
  unused direction has count zero.
- `INTERNAL` means completion is unknown and the channel is inhibited.
  Use the confirmed count if known or `0xffff` for unknown active-write
  progress; a request without a write phase returns zero.

These count and data rules apply to transfers, not the clock and reset
payloads defined in [I²C clock and reset](#i²c-clock-and-reset).

**I²C error rules**

- For write-read, a nonzero read count requires the entire write phase to
  have completed.
- `DATA_NACK` requires a write phase, no read progress, and a short or
  unknown write count.
- `ADDRESS_NACK` has zero read count and either zero write count for the
  first address or the full write count for the read address.
- For `ADDRESS_NACK`, `write_count` is the full requested write count only
  for a write-read whose repeated-START read address is NACKed. A write-only
  or probe operation reports zero write count; no `ADDRESS_NACK` response
  reports `w > 0` with `r == 0`.
- A standalone ten-bit read has zero `write_count` whether its initial
  address phase or the read header after repeated START is NACKed; all
  such read-address NACKs return zero write and read counts.
- After `ARBITRATION_LOST`, `write_count` is the confirmed ACKed prefix or
  `0xffff` for unknown active-write progress; `read_count` is the reliable
  contiguous read prefix. The adapter must not estimate either count or
  send extra clocks, STOP or a bus clear because ownership was lost.
- On failure, attempt STOP if still in control and possible, then release
  the controller's bus drives. After arbitration loss, release without
  STOP. Never generate extra data clocks or perform an implicit bus clear.
  If safe cleanup cannot be established, return `INTERNAL` and inhibit.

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
| 25 | 2 | `operation_ms` | Request deadline in milliseconds |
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

The INFO report is read-only; the adapter stalls `SET_REPORT` without
changing the channel or starting bus work. Each read is one coherent
snapshot of clock, state and counters. Capabilities and limits remain fixed
during a USB session. The host validates the complete report before use.

The counters are best-effort and do not prove an operation's outcome.
`counter_resets` counts successful resets, saturates at `0xffffffff` and
is cleared by a new USB session. The other six `u32` counters wrap modulo
2³² and survive channel reset. `counter_controls` includes clock and reset commands
that start execution, regardless of outcome or response delivery, and excludes
`counter_faults` counts prepared primary
fault responses for statuses `0x13..0x15`, including exchange, clock and reset
execution faults not delivered. Pre-execution rejections do not increment it.
SPI has no bus-specific status; a SPI `BUS_TIMEOUT` prepared after execution began or after
cross-channel serialization began is a fault response. `counter_discards`
counts identifiable discarded Output items;
each item is counted once. If one invalid frame also discards a partial
message, the frame and message count separately. Requests answered with an
error response are not discarded messages. `counter_transactions` counts
exchanges that reached execution. Execution begins when controller setup
for a validated exchange starts, before select assertion. Pre-execution
rejection does not increment it. A timeout during setup is an execution
fault and increments `counter_transactions` once.

TX counts requested transmit data bytes confirmed clocked; it excludes
fill bytes. RX counts complete requested receive bytes retained for the
response; it excludes discarded bytes. Both exclude HID framing and may
include confirmed progress from failed exchanges. They do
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
| Clock | `0x41` | Change the channel clock; the selected setting has been committed |
| Reset | `0x42` | Reset the channel; the reset has completed |

#### SPI clock and reset

Clock uses `cmd 0x41` and reset uses `cmd 0x42`; both use the common message
header. Their requests and responses set both counts to zero and ignore
`target` for execution. Every response echoes `target` unchanged. A nonzero
request count is `MALFORMED`.

A clock request carries one little-endian `u32` ceiling. The adapter commits
the highest available nominal rate not exceeding it. Zero or a ceiling
below `min_hz` is `INVALID`; a ceiling at or above `max_hz` commits
`max_hz`. The clock request is exactly 14 message bytes. An OK clock
response is exactly 14 bytes and carries the committed nominal rate; an
error clock response is exactly 10 bytes. Pre-execution rejection does not
change the clock. After an execution failure, the host must confirm the
rate through INFO before relying on it. If an earlier outcome is unknown,
do not probe another clock or start another exchange until the USB/session
or channel boundary is established.
An SPI OK clock response must carry a committed nominal rate at or below
the request ceiling and within `min_hz..max_hz`.

A reset request and response are exactly 10 message bytes with no command
data. Reset restores and verifies the last committed clock, then establishes
the SPI safe state with all selects inactive. It is an ordinary request and
cannot interrupt active work. While resetting, state is 2. Success publishes
state 0 and the incremented `counter_resets` before OK; failure publishes
state 1 before its error response. A successful reset means safe cleanup
completed and the restored clock was verified, not that an earlier operation
was rolled back or a target accepted reset.

The SPI safe state requires that no clocking is pending, no active exchange
completion may resume, and every advertised or physical select is inactive
for the board. Select deassertion alone is insufficient if a controller
completion or SCK activity can continue after the response is prepared.

An execution cutoff returns `BUS_TIMEOUT` if safe cleanup succeeds;
another execution failure with safe cleanup returns `BUS_ERROR`. Failure to
establish safety returns `INTERNAL` and inhibits the channel. Reset cannot
report success if the last committed clock cannot be restored and verified.
On every started reset, the adapter must publish state 1 on failed execution
before preparing the error response unless the channel is already inhibited.

While inhibited, exchanges and clock changes do not execute. Reset may be
attempted only when safe operation can be established; otherwise the
channel remains inhibited and external intervention may be necessary.

### SPI exchange details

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

| Mode | CPOL | CPHA | Idle level | Sample edge |
| ---: | ---: | ---: | --- | --- |
| 0 | 0 | 0 | Low | Rising |
| 1 | 0 | 1 | Low | Falling |
| 2 | 1 | 0 | High | Falling |
| 3 | 1 | 1 | High | Rising |

Each byte is clocked by eight complete SCK cycles. The final clock must
return to the requested idle level before select deassertion. Select setup,
hold and inter-byte gaps are board-controller timing properties and are not
advertised as a byte-level host setting. A host must allow the adapter to
apply its board timing rather than requiring continuously adjacent clocks.

Reserved `target` bits are `MALFORMED`. An unknown chip-select index,
invalid polarity selection or invalid count combination is `INVALID`.
An unadvertised mode or unsupported bit-order setting is `UNSUPPORTED`.
A count or `max_exchange` violation is `LIMIT`.
The invalid count combination includes `write_count == 0` and
`read_count == 0`; that case is `INVALID`, not `LIMIT`.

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

Each direction count must not exceed its advertised limit. For half duplex,
`write_count + read_count` must not exceed `max_exchange`; for full
duplex, the larger of the two counts must not exceed `max_exchange`.
These checks complete before select assertion or bus clocking and return
`LIMIT` when they fail.

On success, the exchange has completed and the response reports the
requested write count and exactly the requested number of received bytes.
An OK confirms the exchange and select deassertion completed, not that a
target was present or accepted the data.

### SPI response handling

SPI responses follow the [channel stream lifecycle](#channel-stream-lifecycle)
and use its common statuses. No bus-specific status is assigned to SPI.

Pre-execution rejection has zero counts and no data. An execution error may return
complete, reliable receive bytes. `read_count` is their exact number.
A receive byte is reliable only after its complete 8-clock cycle and sample
are confirmed. No byte may be returned from a failed select assertion,
incomplete clock setup or an unconfirmed sample.
The sample reliability is determined by the SPI controller that clocks the
exchange, not by the HID transport or response assembly. A valid complete
response must preserve the controller-confirmed receive prefix and
`read_count`; transport loss or invalid framing makes the response outcome
unknown and does not redefine or truncate that prefix.
If select deassertion or cutoff cleanup fails after the final requested
byte was reliably sampled, the response may use `BUS_TIMEOUT`, `BUS_ERROR`
or `INTERNAL`, while preserving the sampled bytes as the reliable receive
prefix. Use `BUS_TIMEOUT` for cutoff or suspend abort cleanup, `BUS_ERROR`
for a controller failure after execution began, and `INTERNAL` if safe
controller state cannot be established.
`write_count` is the number of requested transmit data bytes confirmed
clocked, excluding fill; `0xffff` means unknown active-write progress.
`0xffff` is valid only while a write is active and its progress cannot be
established; pre-execution rejection and unused directions return zero.
Known counts cannot exceed their requests. For half duplex, returned read data means the write phase
completed, so `write_count` is the full requested write count. These
counts do not establish the target's internal state.
Fill bytes are transmit-only: they do not increment `write_count`,
establish write progress or prove target acceptance.

### Write

A write-only exchange supplies transmit bytes; received bytes are discarded.
The target duplex setting does not affect this operation.

### Read

A read-only exchange transmits a fill byte while the requested bytes are
clocked in. The target duplex setting does not affect the exchange; a
successful response contains the received bytes.

### Half duplex

A half-duplex exchange sends `write_count` bytes, then reads `read_count`
bytes under one chip-select assertion, clocking `write_count + read_count`
bytes in total. Received bytes during the write phase are discarded; the
read phase transmits fill and begins the returned receive sequence.

### Full duplex

A full-duplex exchange clocks the larger of `write_count` and `read_count`.
Sending and receiving start together: the first received byte corresponds to
the first transmitted byte, whether write data or fill. Each subsequent
received byte likewise corresponds to the byte transmitted at the same time.
After the write data runs out, fill is transmitted; after `read_count` bytes
are received, later received bytes are discarded. On an execution error,
returned bytes are the reliable contiguous prefix of the requested receive
positions; no byte may be returned from a later discarded position.

When fill is needed, the adapter uses the request's `fill` byte. These
duplex modes describe the sequence of byte transfers under one select, not
3-wire SPI.

## Security considerations

OHBP provides no authentication or authorization. Any process permitted to
open the adapter HID interface can submit channel requests and drive the
physical buses. OS-level permissions or an exclusive host broker are
responsible for access control.

Device Identity and names are not trust anchors. `signature`, firmware
text and USB serial strings may be duplicated or spoofed. A host must not
use an informational name or firmware version to select capabilities;
capabilities come only from validated channel INFO.

Feature reports and Input reports are untrusted. Hosts and adapters must
validate lengths, report IDs, offsets, counts, reserved fields and arithmetic
before allocation or bus access. Fragment unused bytes must not contain
required data or sensitive stale payloads.

Host applications must not log bus payloads by default. Counters are
aggregate diagnostics and must not reveal a payload or exact target use.
The I²C and SPI operations are security-sensitive: write, read, probe and
exchange requests can change target state or expose bus data.
