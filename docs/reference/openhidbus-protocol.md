# OpenHIDBus protocol reference v1

OpenHIDBus Protocol (OHBP) is a vendor-neutral protocol for carrying I²C and
SPI transactions over USB HID. A host sends requests to an adapter, which
performs the transactions and returns the results.

This document defines version 1 of the protocol. The [host](openhidbus-host.md)
and [device](openhidbus-device.md) guides offer practical implementation advice.

## Contents

- [Overview](#overview)
- [USB HID binding](#usb-hid-binding)
- [Frames](#frames)
- [Messages](#messages)
- [Requests and responses](#requests-and-responses)
- [Sessions and channel state](#sessions-and-channel-state)
- [Reset](#reset)
- [Device Identity](#device-identity-report-0x01) and [discovery](#discovery)
- [System Reset](#system-reset-report-0x02)
- [Channel INFO](#channel-info)
- [I²C](#i²c)
- [SPI](#spi)
- [Security](#security)
- [Revision history](#revision-history)

## Overview

An adapter has one HID interface with these reports:

- **Device Identity** says which protocol version it speaks and how many
  channels it has.
- **System Reset** reboots the whole adapter.
- **Channel INFO** gives one channel's limits, clock and state. It is read-only.
- **Channel data** carries requests to one channel and brings responses back.

A channel is one I²C or SPI bus. The host sends a request, waits for the
response, then sends the next. Channels MAY execute concurrently. Requests that
share a controller or another resource that cannot safely support concurrent use
MUST be serialized.

To start, the host reads Device Identity and each channel's INFO, sets the clock
on the channels it wants, and begins transferring data.

**Wording.** Uppercase MUST, MUST NOT, SHOULD, SHOULD NOT and MAY follow
BCP 14 (RFC 2119 and RFC 8174). Layouts, assigned values and statements of
observable host or adapter behavior are also normative.

**Status.** Protocol version 1 defines the released wire contract. Conformance
is a separate claim for each implementation. The repository's existing
conformance corpus and [conformance plan](openhidbus-conformance.md) do
not provide a v1 test suite or evidence of v1 implementation conformance.

**Document revision.** This is revision 2 of the v1 text. The
[revision history](#revision-history) lists what changed.

## USB HID binding

### Interface and endpoints

| Property | Value |
| --- | --- |
| Speed | Full or high speed |
| Interface class, subclass, protocol | `0x03`, `0x00`, `0x00` |
| Endpoints | One interrupt OUT and one interrupt IN, shared by all channels; `wMaxPacketSize` 64 |
| Polling interval | Full speed: `bInterval` 1. High speed: `bInterval` 1 to 4 |
| Application collection | Exactly one: Usage Page `0xFF4F`, Usage `0x4842` |
| Every report | 64 bytes: the report ID plus 63 data bytes |

Requests travel only on interrupt OUT, and responses only on interrupt IN. The
adapter MUST stall `GET_REPORT(Input)` and `SET_REPORT(Output)`. It MAY stall
`SET_IDLE`, `GET_IDLE`, `SET_PROTOCOL` and `GET_PROTOCOL`, which never change
OHBP state.

The adapter handles each channel's Output reports in the order they arrive. It
MUST NOT halt an endpoint because of what a report contains or how long it is.

During an active session, while USB is operational and unsuspended, no System
Reset has been accepted, and the waiting channel has no transport failure, the
adapter MUST send no more than one Input frame from each other channel before
sending a ready frame on the waiting channel. If the host keeps reading under
these conditions, the adapter MUST eventually send every ready frame.

### Report IDs

| Report ID | Report | Type | Usage |
| --- | --- | --- | --- |
| `0x01` | Device Identity | Feature, read-only | `0x04` |
| `0x02` | System Reset | Feature, read and write | `0x07` |
| `0x20 + 2i` | I²C channel `i` INFO | Feature, read-only | `0x05` |
| `0x21 + 2i` | I²C channel `i` data | Output request, Input response | `0x02`, `0x03` |
| `0x40 + 2i` | SPI channel `i` INFO | Feature, read-only | `0x06` |
| `0x41 + 2i` | SPI channel `i` data | Output request, Input response | `0x02`, `0x03` |

`i` is the channel number, from 0 to 15. I²C and SPI channels are each numbered
from 0 without gaps. All other report IDs are reserved, and the descriptor MUST
NOT declare them.

### Report descriptor

This example has one I²C and one SPI channel. Repeat a family's three report
items for each extra channel, or leave them out if there are none.

```text
06 4f ff 0a 42 48 a1 01     Usage Page 0xFF4F, usage 0x4842, Application
15 00 26 ff 00 75 08        bytes 0..255, 8-bit fields
85 01 09 04 95 3f b1 02     report 0x01: Device Identity Feature
85 02 09 07 95 3f b1 02     report 0x02: System Reset Feature
85 20 09 05 95 3f b1 02     report 0x20: I²C 0 INFO Feature
85 21 09 02 95 3f 91 02     report 0x21: I²C 0 Output
      09 03 95 3f 81 02     report 0x21: I²C 0 Input
85 40 09 06 95 3f b1 02     report 0x40: SPI 0 INFO Feature
85 41 09 02 95 3f 91 02     report 0x41: SPI 0 Output
      09 03 95 3f 81 02     report 0x41: SPI 0 Input
c0                            end collection
```

### Feature reports

Feature reports use the control endpoint. `wIndex` is the interface number,
`wValue` is `0x0300` plus the report ID, and hosts use `wLength` 64.

| Request | `bmRequestType` | `bRequest` |
| --- | --- | --- |
| `GET_REPORT` | `0xA1` | `0x01` |
| `SET_REPORT` | `0x21` | `0x09` |

The adapter MUST stall these requests, with no other effect:

- a request for an ID that is not an advertised Feature report;
- a `GET_REPORT` with `wLength` below 64 (a larger one returns 64 bytes);
- a `SET_REPORT` to anything except report `0x02`; and
- a `SET_REPORT` whose length is not 64 or whose first byte is not the report ID.

Reading changes nothing and returns one consistent snapshot. The adapter MUST
NOT make a Feature request wait for bus work, a channel command or Input
delivery.

Offsets in these layouts include the report ID. The adapter sends zero in
reserved fields. The host MUST check the report length and ID before reading
other fields, then reject any report with a nonzero reserved field.

## Frames

Each data report carries one frame. A sender splits a message across frames
when it is too large for one report. The receiver reassembles frames separately
for each channel and direction.

![A sender divides a message into HID frames, and the receiver reassembles the complete message before passing it to the channel stream protocol.](../diagrams/hid-message-flow.svg)

### Frame layout

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | Identifies the channel |
| 1 | 1 | `frame_flags` | Bit 0: START. Bit 1: END. Bits 2–7: reserved, zero |
| 2 | 1 | `fragment_index` | 0 for the first frame, then one more for each frame |
| 3 | 1 | `fragment_length` | Message bytes in this frame, 1 to 60 |
| 4 | 60 | `fragment_data` | Message bytes, then unused bytes |

START marks the first frame and END the last. A one-frame message sets both.
Every frame except the last is full, with 60 message bytes. The receiver ignores
unused bytes, and the sender MUST NOT leave old data in them.

A channel finishes one message before it starts the next in the same direction.
Frames from different channels can be mixed.

![One 64-byte report with the channel ID, header 03 00 23, 35 message bytes and 25 unused bytes.](../diagrams/hid-single-frame-example.svg)

![Three 64-byte reports with the same channel ID: the first has header 01 00 3c and 60 message bytes; the second has header 00 01 3c and 60 message bytes; the third has header 02 02 0a, 10 message bytes and 50 unused bytes.](../diagrams/hid-three-frame-example.svg)

### Invalid frames

A frame is invalid if:

- the report is not 64 bytes, or its ID is not an advertised data report;
- a reserved flag is set;
- `fragment_length` is 0 or greater than 60, or below 60 without END;
- START comes with a nonzero index, or index 0 comes without START;
- it continues a message that was never started, or skips or repeats an index; or
- the message would grow past `max_message_size`, or reach it without END.

`max_message_size` comes from INFO. It counts message bytes only and is at most
1022, which takes 18 frames.

**The adapter** drops an invalid frame along with any partial message on that
channel, and sends no response. A report with the wrong size or an unknown ID is
dropped without touching a partial message. A valid START replaces a partial
message. Partial messages never time out.

**The host** treats an invalid Input frame, or a START in the middle of a
response, as a [transport failure](#transport-failures).

## Messages

Every request and response starts with the same 10-byte header. Message offsets
don't count the report ID or frame header. All multi-byte numbers in this
document are unsigned and little-endian.

| Message offset | Size | Field | Request | Response |
| ---: | ---: | --- | --- | --- |
| 0 | 2 | `seq` | Request number, not zero | Same value |
| 2 | 1 | `cmd` | Command | Same value |
| 3 | 1 | `status` | Send zero; the adapter ignores it | Result |
| 4 | 2 | `write_count` | Bytes to write | Bytes confirmed written |
| 6 | 2 | `read_count` | Bytes to read | Bytes returned |
| 8 | 2 | `target` | Address or settings | Same value |
| 10 | Variable | Data | Depends on the command | Depends on the command |

| Command | I²C | SPI |
| --- | ---: | ---: |
| [Transfer](#i²c-transfer) or [exchange](#spi-exchange) | `0x20` | `0x40` |
| [Set clock](#clock-command) | `0x21` | `0x41` |
| [Reset channel](#channel-reset) | `0x22` | `0x42` |

### Counts in a transfer response

These rules apply to I²C transfers and SPI exchanges:

- `OK` MUST return both requested counts in full.
- An error can return partial data. `read_count` says exactly how much, and the
  data is always the first bytes of the read, with no gaps. The adapter returns
  only bytes it received reliably.
- `write_count` covers only bytes confirmed on the bus. If the write was in
  progress when the request failed and the adapter cannot determine how many
  bytes were confirmed, `write_count` is `0xffff`.
- Otherwise a count never exceeds the request. An unused direction is zero.

### Clock command

| Message | Length | Data |
| --- | ---: | --- |
| Request | 14 bytes | Rate in Hz, `u32` |
| `OK` response | 14 bytes | Rate now in use, `u32` |
| Error response | 10 bytes | None |

Both counts are always zero, and `target` is only echoed. [I²C](#i²c-clock) and
[SPI](#spi-clock) choose the rate differently.

The rate in use is called the **committed clock**, and INFO reports it as
`clock_hz`. Only a successful clock command changes it. Until then, it is a
startup rate chosen by the adapter. Rates are nominal.

## Requests and responses

![Normal channel request and response: the host sends an Output request, the adapter processes it and returns an Input response, and the host validates it before sending the next request.](../diagrams/channel-request-response.svg)

Each channel handles one request at a time. During a session, the host MUST
wait for a valid response before sending the next request. It may continue
without a response only if it knows the previous request was never fully
delivered and none of its frames can still reach the adapter.

The adapter marks a channel busy when it has a complete request. The channel
stays busy until the adapter commits the final response frame to the IN
endpoint, drops the request, or the session ends. The adapter MUST clear the
busy state when it commits that final frame, before the host can receive it.
USB can deliver a committed frame without further firmware action. The adapter
preserves response-frame order. While busy, it drops new Output reports for
that channel without replying. It sends no unsolicited messages.

**Execution** begins when the adapter starts to carry out a request that has
passed every [check](#checking-a-request), including setting up the controller.
Checking the request and waiting for shared hardware come before execution.
Waiting for a free I²C bus is part of execution.

![Channel stream lifecycle: a complete request is discarded, rejected or executed; the host checks any response before sending another request.](../diagrams/channel-stream-lifecycle.svg)

### Checking a request

The adapter checks each request in this order and stops at the first match:

| Order | Problem | Result |
| ---: | --- | --- |
| 1 | Shorter than 10 bytes, or `seq` is zero | Dropped, no response |
| 2 | Same `seq` as the last answered request | `DUPLICATE` |
| 3 | Unknown command for this channel | `UNKNOWN_COMMAND` |
| 4 | Wrong length, reserved bit set, or nonzero count in a clock or reset request | `MALFORMED` |
| 5 | Invalid target, combination of counts, or parameter | `INVALID` |
| 6 | Feature or setting not supported | `UNSUPPORTED` |
| 7 | Count above an advertised limit | `LIMIT` |
| 8 | Channel is inhibited, unless this is a [reset](#channel-reset) that is safe to try | `CONTROLLER_INHIBITED` |
| 9 | Transfer or exchange before the clock is set | `CLOCK_NOT_SET` |
| 10 | Shared hardware not available in time | `RESOURCE_BUSY` |

A request waiting for shared hardware gets `CONTROLLER_INHIBITED` if that
hardware becomes unsafe while the request waits.

Rejected requests have no bus effect; their responses contain zero counts and
no data. The adapter drops a request longer than `max_message_size` during
reassembly and sends no response.

### Status values

“All” means all commands assigned to the channel. An unassigned command can
receive only `DUPLICATE` or `UNKNOWN_COMMAND`, in [validation order](#checking-a-request).

| Status | Meaning | Used by |
| --- | --- | --- |
| `0x00 OK` | Command completed | All |
| `0x01 MALFORMED` | Wrong length or reserved field | All |
| `0x03 UNKNOWN_COMMAND` | Command not assigned to this channel | Unassigned commands |
| `0x04 UNSUPPORTED` | Feature or setting not supported | Transfer, exchange, I²C clock |
| `0x05 INVALID` | Invalid target, count or parameter | Transfer, exchange, both clock commands |
| `0x06 LIMIT` | Count above an advertised limit | Transfer, exchange |
| `0x07 BUS_BUSY` | Bus not free, so no START was sent | I²C transfer |
| `0x08 DUPLICATE` | `seq` matches the last answered request | All, plus unassigned commands |
| `0x09 RESOURCE_BUSY` | Shared hardware not available in time | All |
| `0x0a CONTROLLER_INHIBITED` | Channel is inhibited | All |
| `0x0b CLOCK_NOT_SET` | Clock not set in this session | Transfer, exchange |
| `0x10 ADDRESS_NACK` | Address not acknowledged | I²C transfer |
| `0x11 DATA_NACK` | Written byte not acknowledged | I²C transfer |
| `0x12 ARBITRATION_LOST` | Lost control of the bus | I²C transfer |
| `0x13 BUS_TIMEOUT` | Stopped by a time limit or USB suspend | All |
| `0x14 BUS_ERROR` | Any other failure during execution | All |
| `0x15 INTERNAL` | Safe state not established; outcome unknown | All |

Other values are reserved. Status identifies what happened without relying on
the number alone:

- `MALFORMED`, `UNKNOWN_COMMAND`, `UNSUPPORTED`, `INVALID`, `LIMIT`,
  `DUPLICATE`, `RESOURCE_BUSY`, `CONTROLLER_INHIBITED` and `CLOCK_NOT_SET`
  occur before execution.
- `BUS_BUSY` occurs after execution begins during I²C bus acquisition, but
  before START. No bus transaction begins.
- `ADDRESS_NACK`, `DATA_NACK`, `ARBITRATION_LOST`, `BUS_TIMEOUT`, `BUS_ERROR`
  and `INTERNAL` occur after execution begins. The failure may happen during
  controller setup or later, so the bus may or may not have been used.

**Safe state.** Statuses `0x10` to `0x14` guarantee that the request has stopped
and cannot resume. They also guarantee that the adapter has released the bus:
I²C lines are released, or the SPI clock has stopped and every chip select is
inactive. If the adapter cannot guarantee this state, it MUST return
`INTERNAL`. Otherwise, it reports the first failure. For example, a NACK
followed by a failed STOP remains a NACK if the adapter subsequently
establishes the required safe state.

### Sequence numbers

`seq` matches each response to its request. It MUST be nonzero, and each
request on a channel MUST use a value different from the previous request.
After `0xffff`, the next value may be 1.

The adapter remembers the last `seq` it answered with a status other than
`DUPLICATE`. If a request repeats that value, the adapter returns `DUPLICATE`
without running it. This result says nothing about whether the earlier request
ran.

### Time limits

For every complete request, the adapter MUST finish validation and prepare any
required response within `operation_ms` of accepting the END frame. This
deadline applies while the session remains active, no System Reset has been
accepted, and adapter-side transport can deliver the response. A short header
or zero sequence is discarded without a response. The deadline covers
validation, waiting, execution, cleanup and response preparation, but not USB
delivery.

If USB suspends before execution begins, the adapter MUST keep the request
unexecuted and preserve its remaining deadline. When USB resumes, the adapter
resumes processing. It MUST NOT report `BUS_TIMEOUT` solely because execution
has not begun. Suspended time follows the rules in
[Suspend and resume](#suspend-and-resume).

The adapter sets a cutoff that leaves time within `operation_ms` for cleanup
and response preparation. It MUST choose its advertised limits, accepted
clocks and cutoff so that every valid I²C transfer and SPI exchange completes
before the cutoff when there is no resource or bus contention, target-induced
delay, target-generated I²C address or data NACK, bus or peripheral fault, or
USB suspend. The calculation includes adapter setup and scheduling. The timing
inequalities for [I²C](#i²c-info) and [SPI](#spi-info) are necessary, but not
sufficient, to prove this requirement. The adapter chooses the cutoff
internally; it does not advertise a separate cutoff value.

When the cutoff is reached, or an already executing operation is aborted, the
status depends on what the adapter was doing:

| Cutoff or abort while | Status |
| --- | --- |
| Waiting for shared hardware | `RESOURCE_BUSY` |
| I²C: waiting for a free bus | `BUS_BUSY` |
| Executing a command, except during I²C bus acquisition before START | `BUS_TIMEOUT` |
| Any of these, if the adapter cannot reach a safe state after execution begins | `INTERNAL` |

Validation, cleanup and response preparation must also fit within the deadline.
Missing the deadline while validating or preparing a rejection violates the
timing requirement. It does not mean execution began and does not justify
`BUS_TIMEOUT`.

The host waits for a finite period. It MUST allow at least `operation_ms` plus
the USB delivery time it expects for its selected backend. OHBP sets no
protocol-wide upper bound for USB delivery. If the host's deadline expires
before a valid response arrives, the host treats the event as a
[transport failure](#transport-failures), even though the adapter may still
deliver the response later. Expiry alone does not show that the adapter
violated `operation_ms` or its eventual-delivery requirement. The host chooses
its deadline for its operating system and backend. Exclude USB-suspended time
from this wait.

### Valid responses

A response must match the outstanding request's channel, `seq`, `cmd` and
`target`. Its length, counts and data must follow the command's rules. The
host MUST treat a response as a [transport failure](#transport-failures) if
its [status](#status-values) does not apply to the requested command.

### Transport failures

A transport failure means the host and adapter may be out of sync. It occurs
when:

- no valid response arrives in time;
- an Input frame or response is invalid, or nobody asked for it; or
- an interrupt endpoint halts.

It affects one channel. If an endpoint halts or the host cannot identify the
channel, it affects all channels. The outcome of an outstanding request is then
**completion unknown**: the request may or may not have run. The host MUST NOT
resend it automatically and MUST wait for a new session before using the
affected channel.

If the adapter cannot process Output in order or deliver a complete response
for a channel, it sets that channel to state 1. Until the session ends, it
sends no Input and accepts no Output on that channel. Feature report reads
remain available.

## Sessions and channel state

### USB sessions

A session starts when the adapter's interface becomes configured. An initial
`SET_CONFIGURATION` that configures the interface starts one session; it does
not also end that session. An active session ends on a USB reset, disconnect,
power loss, adapter restart, an accepted `SET_CONFIGURATION`, or an accepted
`SET_INTERFACE` for this interface, even if the current setting is selected.
If the interface remains configured, a new session starts at once; otherwise it
starts when the interface is configured again.

Every session starts with no outstanding requests, partial messages, responses
or remembered `seq` values. Counters start at zero. Each channel starts in
state 3, or state 1 if it is unsafe to use.

**`session_id`** in INFO lets the host notice a new session. It is nonzero and
the same for every channel. While the adapter has power, it MUST differ from
the previous session's value. A later session may reuse a value, so a match
alone cannot prove that the session is unchanged.

**Old traffic and ownership.** The adapter MUST stop old work and MUST NOT send
old responses in a new session. Data messages carry no `session_id`; therefore,
the adapter cannot distinguish a request sent before the session changed from
any other request. It processes that request normally.

Before writing, the host MUST have exclusive ownership of the interface. Before
using a channel, it MUST ensure that earlier requests on that channel cannot
still execute or arrive, and that earlier responses cannot be mistaken for its
own. These checks apply both when taking ownership and when starting a session.
If the host cannot establish a clean channel for the current session, it MUST
start a new session and exclude old traffic, or refuse to use the channel.
The host needs more than rediscovery and a matching `session_id` to establish a
clean channel. It may keep using independently tracked requests on other
channels. Any unanswered request has an unknown outcome.

An exclusively owning host MAY use System Reset even if it has not excluded
earlier channel traffic. The host's own policy determines whether the reset is
authorized; OHBP provides no host authentication or authorization. Before
resetting, the host MUST stop sending channel Output and ensure that no earlier
System Reset write can still arrive. Outstanding requests keep their unknown
outcomes.
After reboot, the host MUST exclude old traffic before using channels in the new
session.

When the host detects a session change, it stops using all channels, treats
unresolved requests as completion unknown, and repeats discovery before
writing again. Results from the old session cannot establish the new session's
state. The host also treats an unexpected `CLOCK_NOT_SET`, or state 3 on a
channel whose clock was set in the expected session, as a possible session
change. A matching `session_id` alone cannot prove continuity or rule out old
traffic.

### Channel states

| State | Meaning | What it accepts |
| ---: | --- | --- |
| 0 | Ready | Everything |
| 1 | Inhibited: not safe or not ready to use | Channel reset, if safe to try |
| 2 | A channel reset is running | Nothing |
| 3 | Clock not set in this session, whatever `clock_hz` shows | Clock and channel reset |

Other values are reserved. State 2 indicates a reset is running, but an unsafe
shared-hardware condition can override it with state 1 while the reset is still
running. The normal [busy-channel rules](#requests-and-responses) still apply.

After a host-detected transport failure, the host cannot infer the adapter's
state from the failure alone. It MUST NOT try to recover the affected channel
with a channel-reset command; the state-1 reset entry in the table applies only
when the stream remains synchronized. The adapter-side conditions that require
state 1 and prohibit further Input and Output are in
[Transport failures](#transport-failures).

The adapter updates INFO before it sends the response. In the absence of a
later event, command results have these effects:

| Response | New state |
| --- | --- |
| Any command: `0x01` to `0x0b` | No change |
| Any command: `INTERNAL` | 1 |
| Transfer or exchange: `OK` | 0 |
| Transfer or exchange: `0x10` to `0x14` | 0, or 1 if the committed clock or pin routing can't be confirmed |
| Clock: `OK` | 0 |
| Clock: `BUS_TIMEOUT` or `BUS_ERROR` | No change, or 1 if the previous clock or pin routing can't be confirmed |
| Reset: `OK` | 0, or 3 if the clock hasn't been set in this session |
| Reset: `BUS_TIMEOUT` or `BUS_ERROR` | 1 |

After an `OK` clock or reset response, the host reads INFO before sending the
next request on that channel. It checks the expected `session_id`, state and
committed clock. If the session changed, it follows
[USB sessions](#usb-sessions). It sends no bus work until INFO confirms the
channel is ready at the expected clock.

If a channel remains ready after a failure, later bus work uses its committed
clock and correct routing. The adapter starts bus work only when it can ensure
both.

### Shared hardware

Channels may share a controller or pins. The adapter then runs their requests one
at a time, each with its own channel's clock and settings, and without causing
activity on another channel's bus.

If shared hardware becomes unsafe, every channel that uses it goes to state 1,
whatever the table above says, and waiting requests get `CONTROLLER_INHIBITED`.
Each affected channel needs its own reset. A reset succeeds only after the
shared hardware is safe for every channel that uses it.

If shared hardware becomes unsafe while a dependent channel's reset is
executing, that channel also enters state 1, even though its reset is still
running. The reset MAY continue only while it is safe to do so, and the channel
stays in state 1 until the reset finishes. The reset can satisfy that channel's
reset requirement only if it establishes the required safe state and restores
the committed clock after the unsafe event, with the shared hardware safe for
every dependent channel. Otherwise it fails using the applicable status and
safe-state rules. Other affected channels still need their own resets.

If shared hardware becomes unsafe after a channel reset has completed, state 1
takes precedence over the reset's final state, even before its response is
prepared or sent. A reset that completed successfully returns `OK`; if its
response is already prepared, the adapter sends it without changing or
delaying it solely because of the later unsafe condition. That `OK` reports
that the reset completed; it does not mean the hardware is still safe when the
host receives the response.

### Suspend and resume

Suspend preserves the session, channel state and unsent responses. If the
adapter cannot preserve them, it MUST detach and reattach. On suspend, the
adapter MAY abort an executing operation; the resulting status follows
[Time limits](#time-limits). The adapter either completes or stops a bus
operation; it never pauses one. Time spent executing, cleaning up or preparing
the response during suspend counts toward `operation_ms`. Other suspended time
does not.

## Reset

A channel reset recovers one channel and keeps the session. A
[System Reset](#system-reset-report-0x02) reboots the adapter and starts a new
session. Resets affect protocol state only: they cannot undo bus activity,
resolve an unknown request outcome or reset attached devices.

### Channel reset

The request and response are 10 bytes with zero counts; the response echoes
`target`. A reset follows the normal request path and cannot interrupt work
already in progress.

`OK` means the channel has reached its [safe state](#status-values) and its
committed clock is active again. The I²C bus may still be busy. A reset
preserves counters. If the adapter cannot safely reset an inhibited channel,
it returns `CONTROLLER_INHIBITED`.

When reset execution begins, the adapter publishes state 2 before attempting
recovery. A rejection before execution leaves the previous state unchanged.

Before the adapter sends the first frame of a reset response, it MUST publish
the final state 0, 1 or 3 described for that response, unless shared hardware
has become unsafe since the reset completed. It MUST NOT publish a ready reset
response while INFO is state 2. The unsafe condition takes precedence as
described in [Shared hardware](#shared-hardware).

## Device Identity report `0x01`

Read-only Feature report:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x01` |
| 1 | 4 | `signature` | `4f 48 42 31` (`OHB1`) |
| 5 | 8 | `mcu_name` | Controller name |
| 13 | 8 | `board_name` | Board name |
| 21 | 1 | `protocol_version` | `0x01` |
| 22 | 1 | `firmware_major` | Firmware major |
| 23 | 1 | `firmware_minor` | Firmware minor |
| 24 | 1 | `firmware_patch` | Firmware patch |
| 25 | 1 | `i2c_count` | Number of I²C channels, 0 to 16 |
| 26 | 1 | `spi_count` | Number of SPI channels, 0 to 16 |
| 27 | 37 | `reserved` | Zero |

- `signature` identifies this Device Identity layout, and `protocol_version`
  identifies the wire protocol. Any incompatible change gets a new version,
  so a higher number doesn't mean compatible. The version is one unsigned
  byte: `0x00` is reserved, and `0x01` identifies this release. Values
  `0x02..0xff` are reserved for future protocol versions. There is no
  major/minor split or version negotiation. Hosts MUST accept only versions
  they implement.
- Names are printable ASCII (`0x20` to `0x7e`), padded with zeros. All zeros means
  no name, and the host treats a malformed name as no name.
- Firmware version `0.0.0` means unknown. Names and firmware version don't
  indicate what the adapter supports.
- There is at least one channel.
- This report has no unique ID, so the adapter SHOULD have a unique USB serial
  string.

### Discovery

In every new session, before it writes anything, the host:

1. finds the application collection with Usage Page `0xFF4F` and Usage `0x4842`,
   containing Feature report `0x01`;
2. reads Device Identity and checks `signature`, then `protocol_version`, then
   the rest;
3. checks that the declared reports match the [Report IDs](#report-ids) and
   channel counts exactly; and
4. reads and checks INFO for each channel.

If step 1, 2 or 3 fails, the host MUST NOT write to the interface. If a
channel's INFO is invalid, the host skips that channel and may use the others.
Different `session_id` values across channels mean the session changed during
discovery; the host starts discovery again. Discovery has a finite time limit.
If the host cannot establish a usable session in time, it stops.

## System Reset report `0x02`

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x02` |
| 1 | 1 | `action` or `status` | Write: `0x01` Reboot. Read: `0x00` Ready, `0x01` Rebooting |
| 2 | 62 | `reserved` | Zero |

The adapter stalls a write with any other action or a nonzero reserved byte. Other
status values are invalid.

The adapter accepts a reboot when the control transfer's status stage completes;
before that, nothing happens. It then:

1. stops all bus work, drops Output, sends no more Input, returns `Rebooting` to
   reads and stalls further writes to this report; and
2. detaches from USB, restarts and reattaches, even if stopping the bus work
   failed.

The adapter MUST remain detached long enough for the USB stack to register
removal of the old device before the adapter enumerates again, provided the
host and USB path are operational. The protocol requires no application-level
removal notification. The required interval depends on the host and hub, so the
protocol sets no universal duration. The new session starts in `Ready`. A
completed write confirms that the adapter accepted the reboot, not that reboot
has finished.

The host waits for the adapter for a finite time. If acceptance is uncertain,
the host MUST NOT repeat the write in the same session or replay it
automatically in a later session. A new reboot request requires authorization
under the host's policy, exclusive ownership of the interface, stopped channel
Output, and proof that no earlier System Reset write can still arrive.

Before using the returning adapter, the host MUST confirm its identity.
If the host cannot confirm it, the host stops.

## Channel INFO

I²C and SPI each have their own INFO layout, but share these rules. Only `state`,
`clock_hz` and the counters change during a session. INFO is valid only if:

- the report ID, `state` and reserved fields have defined values;
- `session_id` and `operation_ms` are both nonzero;
- `max_message_size` is 14 to 1022; and
- the extra checks for [I²C](#i²c-info) or [SPI](#spi-info) pass.

### Diagnostic counters

INFO has seven `u32` counters in this order. They help with debugging, but they
cannot establish how a request ended.

| Counter | What it counts |
| --- | --- |
| `counter_resets` | Successful channel resets. Stops at `0xffffffff` |
| `counter_controls` | Clock and reset commands that entered execution |
| `counter_transactions` | I²C transfers that sent START, or SPI exchanges that entered execution, including controller setup |
| `counter_tx_bytes` | Data bytes confirmed written, without I²C address or SPI `fill` bytes |
| `counter_rx_bytes` | Data bytes received, without bytes that SPI throws away |
| `counter_faults` | Responses prepared with status `0x10` to `0x15`, even when USB fails to deliver them |
| `counter_discards` | Output reports, frames and messages dropped on this channel |

All except `counter_resets` wrap around. They start at zero in each session, and
a channel reset doesn't clear them.

When the adapter prepares a transfer or exchange response, it adds the
response's `write_count` to `counter_tx_bytes`, unless that count is `0xffff`.
It adds the `read_count` to `counter_rx_bytes`, so bytes left out of
`read_count` are not counted. Both apply even when USB fails to deliver the
response. If no response is prepared, for example after an adapter-side
transport failure, neither counter changes.

If an invalid frame takes a partial message with it, `counter_discards` counts
both. It doesn't count a partial message replaced by a new START, a request
answered with an error, or anything cleared when a session ends. A report with
the wrong size counts if its ID is one of the channel's data reports. A report
with an unknown ID belongs to no channel, so no counter changes. After an
[adapter-side transport failure](#transport-failures), each Output report that
arrives on the channel counts once; a partial message cleared by the failure
does not.

## I²C

### I²C INFO

Read-only Feature report `0x20 + 2i`:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x20 + 2i` |
| 1 | 1 | `features` | Bit 0: ten-bit addresses. Bit 1: write-read. Bit 2: address probe. Bits 3–7: reserved, zero |
| 2 | 1 | `state` | [Channel state](#channel-states) |
| 3 | 1 | `topology` | 1: single master. Other values are reserved |
| 4 | 2 | `max_write` | Largest `write_count` |
| 6 | 2 | `max_read` | Largest `read_count` |
| 8 | 2 | `max_message_size` | Largest message |
| 10 | 4 | `clock_hz` | Committed clock in Hz |
| 14 | 2 | `stretch_ms` | Clock-stretch limit in ms. 0: no separate limit |
| 16 | 2 | `operation_ms` | [Time limit](#time-limits) in ms |
| 18 | 28 | Counters | [Seven `u32` counters](#diagnostic-counters) |
| 46 | 4 | `session_id` | [Session](#usb-sessions) value |
| 50 | 14 | `reserved` | Zero |

Every I²C channel supports seven-bit addresses, writes and reads. Besides the
[shared checks](#channel-info), INFO is valid only if:

- `topology` is 1;
- `max_write` and `max_read` are each 1 to `max_message_size - 10`;
- `stretch_ms` is no more than `operation_ms`;
- `clock_hz` is 1 to 1,000,000; and
- the largest transfers it allows fit in the time limit.

**Timing requirements.** At the committed clock, every supported transfer
within the limits MUST satisfy this inequality, using the values under
[Target address](#target-address):

```text
operation_ms * clock_hz >=
    1000 * (9 * (write_count + read_count + address_bytes) + conditions)
```

This is a minimum. Clock stretching and other delays can still cause a timeout.

**Bus acquisition.** Before the initial START, a low SCL or SDA keeps the bus
busy. If the adapter is still waiting for a free bus at the cutoff, it follows
the [`BUS_BUSY` rules](#time-limits). The `stretch_ms` limit applies only
after START.

**Clock stretching.** Each stretch starts when the adapter releases SCL and
an external device holds it low. It ends when the adapter observes SCL high.
Apply `stretch_ms` separately to each continuous stretch. Exclude time the
adapter itself drives SCL low.

For nonzero `stretch_ms`, the adapter MUST allow a
device to stretch the clock for that long unless the adapter's
[cutoff](#time-limits) is reached first. It MUST give up with `BUS_TIMEOUT`
after `stretch_ms + 1 + floor(stretch_ms / 8)`, and MAY do so in between.
The cutoff can end a stretch before `stretch_ms`; the resulting status follows
the time-limit rules.

### I²C clock

The host requests an exact rate. On success, the adapter returns that rate.

- Zero or greater than 1,000,000 Hz is `INVALID`.
- The adapter returns `UNSUPPORTED` for a rate it cannot produce, a rate that
  fails the check above, or a rate that cannot meet the
  [cutoff requirement](#time-limits).

INFO doesn't list the supported rates, but the current `clock_hz` always works.

### I²C transfer

A request is `10 + write_count` bytes and a response is `10 + read_count` bytes.
Each request is one complete bus transaction:

| `write_count` | `read_count` | Operation | On the bus (seven-bit) |
| ---: | ---: | --- | --- |
| >0 | 0 | Write | S, address-write, data, P |
| 0 | >0 | Read | S, address-read, data, P |
| >0 | >0 | Write-read (feature bit 1) | S, address-write, data, Sr, address-read, data, P |
| 0 | 0 | Address probe (feature bit 2) | S, address-write, P |

S is START, Sr is repeated START and P is STOP. On a completed read, the adapter
ACKs every data byte except the last requested byte, which it NACKs before STOP.
If a read fails early, its last received byte may already have been ACKed.

`OK` means every address and written byte was ACKed, all data arrived and STOP
completed.

These checks add to the [general validation order](#checking-a-request):

| Problem | Status |
| --- | --- |
| Seven-bit target outside `0x08` to `0x77` | `INVALID` |
| Ten-bit target, write-read or address probe needs a feature the adapter did not advertise | `UNSUPPORTED` |
| `write_count` above `max_write`, or `read_count` above `max_read` | `LIMIT` |

#### Target address

| `target` bits | Meaning |
| ---: | --- |
| 0–9 | Address, without the R/W bit |
| 10–14 | Reserved, zero |
| 15 | Ten-bit address (feature bit 0) |

Seven-bit addresses are `0x08` to `0x77`, and anything else is `INVALID`. Ten-bit
addresses are `0x000` to `0x3ff`.

| Transfer | Address bytes on the bus | `address_bytes` | `conditions` |
| --- | --- | ---: | ---: |
| Seven-bit write, read or probe | `(address << 1) \| R/W` | 1 | 2 |
| Seven-bit write-read | The same, once per phase | 2 | 3 |
| Ten-bit write or probe | `11110 A9 A8 0`, `A7..A0` | 2 | 2 |
| Ten-bit read or write-read | `11110 A9 A8 0`, `A7..A0`; after Sr, `11110 A9 A8 1` | 3 | 3 |

A ten-bit read sends the write address first, then goes straight to Sr.

#### I²C errors

These add to the [general count rules](#counts-in-a-transfer-response):

| Status | `write_count` | `read_count` |
| --- | --- | --- |
| `BUS_BUSY` | 0 | 0 |
| `ADDRESS_NACK` | 0, or the full count if a write-read's read address was NACKed | 0 |
| `DATA_NACK` (write or write-read) | Less than requested, or `0xffff` | 0 |
| Other `0x10` to `0x15` | Bytes ACKed, or `0xffff` | Bytes received |

In a write-read, any returned data means the whole write completed.

After a failure that occurs after START has been sent, the adapter attempts STOP
if it still controls the bus, then releases SDA and SCL. A failure before START
is sent, including I²C `BUS_BUSY`, does not attempt STOP. After losing
arbitration it MUST NOT send STOP or more clocks. It MUST NOT try to clear the
bus by itself. The device may have acted on the request even if both counts are
zero.

## SPI

### SPI INFO

Read-only Feature report `0x40 + 2i`:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x40 + 2i` |
| 1 | 1 | `features` | Bit 0: LSB first. Bits 1–3: reserved, zero. Bits 4–7: SPI modes 0–3 |
| 2 | 1 | `state` | [Channel state](#channel-states) |
| 3 | 1 | `cs_count` | Number of chip selects, 1 to 8 |
| 4 | 1 | `cs_high` | Bit `n`: select `n` is active-high. Otherwise active-low |
| 5 | 2 | `max_write` | Largest `write_count` |
| 7 | 2 | `max_read` | Largest `read_count` |
| 9 | 2 | `max_exchange` | Most bytes clocked in one exchange |
| 11 | 2 | `max_message_size` | Largest message |
| 13 | 4 | `clock_hz` | Committed clock in Hz |
| 17 | 4 | `min_hz` | Lowest clock in Hz |
| 21 | 4 | `max_hz` | Highest clock in Hz |
| 25 | 2 | `operation_ms` | [Time limit](#time-limits) in ms |
| 27 | 28 | Counters | [Seven `u32` counters](#diagnostic-counters) |
| 55 | 4 | `session_id` | [Session](#usb-sessions) value |
| 59 | 5 | `reserved` | Zero |

Every SPI channel supports MSB first, half duplex and full duplex. The board
fixes how each chip select is wired and which level is active. Besides the
[shared checks](#channel-info), INFO is valid only if:

- at least one SPI mode is set;
- `cs_count` is 1 to 8, and `cs_high` has no bits set at or above `cs_count`;
- `max_exchange` is at least 1;
- `max_write` is 1 to the smaller of `max_exchange` and `max_message_size - 11`;
- `max_read` is 1 to the smaller of `max_exchange` and `max_message_size - 10`;
- `0 < min_hz <= clock_hz <= max_hz`; and
- the largest exchange fits in the time limit at the lowest clock:
  `operation_ms * min_hz >= 8000 * min(max_exchange, max_write + max_read)`.

As with I²C, the last check is a minimum.

### SPI clock

The host requests a maximum rate. The adapter selects its highest supported
rate at or below that limit and returns the selected rate on success.

- Zero is `INVALID`.
- A value below `min_hz` is `INVALID`. A value equal to `min_hz` is valid.
- `max_hz` or above selects `max_hz`.
- Asking for the current `clock_hz` keeps it.

INFO doesn't list the rates in between.

### SPI exchange

One exchange asserts a chip select, clocks the data and releases the select.

A request is `11 + write_count` bytes: the header, one `fill` byte, then the data
to send. `fill` is what the adapter sends when it has no write data, and is
always present. A response is `10 + read_count` bytes: the header, then the
received data.

| `target` bits | Meaning |
| ---: | --- |
| 0–7 | Chip-select number |
| 8–9 | SPI mode: `2 * CPOL + CPHA` |
| 10 | 0: MSB first. 1: LSB first (feature bit 0) |
| 11 | Active level you expect for the select. 0: low. 1: high |
| 12 | 0: full duplex. 1: half duplex |
| 13–15 | Reserved, zero |

| Operation | Bytes clocked | Sent | Returned |
| --- | --- | --- | --- |
| Write only | `write_count` | Write data | Nothing |
| Read only | `read_count` | `fill` | Everything received |
| Half duplex | `write_count + read_count` | Write data, then `fill` | What arrives after the write data |
| Full duplex | The larger count | Write data, then `fill` if needed | The first `read_count` bytes received |

Bit 12 matters only when both counts are nonzero. In full duplex, the first
returned byte is the one that arrived while the first byte was sent. Half duplex
is about the order of the bytes, not 3-wire SPI.

| Problem | Status |
| --- | --- |
| Unknown chip select, or both counts zero | `INVALID` |
| Mode or bit order not supported, or bit 11 doesn't match `cs_high` | `UNSUPPORTED` |
| A count above its limit, or more bytes clocked than `max_exchange` | `LIMIT` |

**Signals.** SCK rests at the CPOL level before the adapter asserts the select.
On normal completion, SCK returns to that level before the adapter releases
the select. Each complete byte takes exactly eight clock cycles, with no extra edges
while the select is asserted. Data is sampled on the first edge of each cycle if
CPHA is 0, and on the second if CPHA is 1. The adapter presents each MOSI bit
on the opposite edge from its sampling edge, except that with CPHA 0 the first
bit is valid before the first edge. MOSI remains valid through each sampling
edge. Select timing and gaps between bytes depend on the board.

`OK` means the exchange finished and the select was released.

#### SPI errors

If the adapter aborts an exchange with the select asserted, it MUST stop
clocking, release the select, then restore SCK to the CPOL level. If SCK
stops away from idle, the adapter MUST NOT generate another edge while the
select is active. The [safe-state rules](#status-values) still apply.

These add to the [general count rules](#counts-in-a-transfer-response):

- `write_count` counts write data only, not `fill`.
- In half duplex, any returned data means the whole write completed.
- In full duplex, a known `write_count` MUST be at least the smaller of the
  requested `write_count` and the returned `read_count`.
- If the exchange fails after the last byte, the received data is still returned.

## Security

OHBP provides no access control. Any program that can open the interface can
drive the buses and reboot the adapter; the adapter cannot distinguish one
program from another. Names, serial numbers and other identity fields are
copyable, so they do not prove who is using the device.

Both sides MUST treat incoming reports as untrusted. Before using a report, they
MUST validate its length, ID, counts, reserved fields and arithmetic.

[Diagnostic counters](#diagnostic-counters) MUST count only the defined
events. They MUST NOT encode payload data or device addresses. With the same
starting values and counted events, changing the payload or address MUST NOT
change the counter values. Counters can still reveal traffic patterns. For
example, a target that NACKs a write can change the number of confirmed bytes.

## Revision history

The document revision identifies the text of this reference. It is separate from
`protocol_version`, which stays `0x01`, and the adapter does not report it. State
the revision when claiming or testing conformance.

| Revision | Date | Status |
| ---: | --- | --- |
| 2 | 2026-12-26 | Released |
| 1 | 2026-12-26 | Superseded. Repository commit `dbf58b2` |

A document revision covers only compatible changes: the wire encoding stays the
same, and hosts and adapters written to an earlier revision still interoperate.
It may clarify or tighten behavior, so an implementation may need changes to
conform to it. An incompatible change needs a new
[`protocol_version`](#device-identity-report-0x01) instead.

After a revision is released, any change to required behavior gets a new
revision number. Changes to formatting or links do not.

### Changes in revision 2

- [Shared hardware](#shared-hardware) that becomes unsafe during or after a
  [channel reset](#channel-reset) puts the channel in state 1, ahead of the
  reset's own state.
- A reset that completed successfully before a later unsafe condition still
  prepares and sends `OK`. A reset interrupted by unsafe hardware succeeds only
  if it re-establishes safety and restores the committed clock.
- A host cannot infer the adapter's [channel state](#channel-states) from a
  transport failure that the host detected.
- [Diagnostic counters](#diagnostic-counters) count only the defined events and
  do not encode payload data or addresses.
- `counter_tx_bytes` and `counter_rx_bytes` follow the counts in each prepared
  response. A `write_count` of `0xffff` adds nothing.
- `counter_discards` counts a wrong-size report that has a channel's data report
  ID, and does not count a report with an unknown ID. It also counts Output
  reports refused after an adapter-side transport failure.
