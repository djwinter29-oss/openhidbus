# OpenHIDBus protocol reference

OpenHIDBus Protocol (OHBP) lets a computer talk to I²C and SPI devices through
a USB adapter. It uses ordinary USB HID reports. OHBP is a proposed
vendor-neutral protocol, not an official USB standard.

This document defines what crosses the wire and what each side can rely on. How
to build either side is up to you; the [host](openhidbus-host.md) and
[device](openhidbus-device.md) references offer advice.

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
- [Changes from the current specification](#changes-from-the-current-specification)
- [Security](#security)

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

**Wording.** MUST, MUST NOT, SHOULD, SHOULD NOT and MAY have the meanings in
BCP 14 (RFC 2119 and RFC 8174) when written in capitals. Layouts, assigned
values and plain statements of what a host or adapter does are also part of the
protocol.

**Status.** This is a proposal. The current
[OHBP specification](../../spec/openhidbus-protocol.md) applies until
maintainers replace it. They still need to approve signature `OHB2`, version
`0x02`, statuses `0x09` and `0x0b`, the `session_id` field and the removal of
`device_uid`. The [conformance scenarios](openhidbus-conformance-scenarios.md#conformance-evidence)
describe the evidence needed for conformance claims.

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

While the session remains active, the adapter is not rebooting, USB is working
and unsuspended, and the waiting channel has no adapter-side transport failure:
once an Input frame is ready, at most one Input frame from each other channel
may be sent before it. If the host keeps reading under those conditions, every
such frame MUST eventually be sent.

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

In these layouts, offsets include the report ID. The adapter sends reserved
fields as zero. The host MUST check the length and report ID before it uses any
other field, and rejects a report with a nonzero reserved field.

## Frames

A data report carries one frame. A message that doesn't fit in one frame is
split over several. Each channel and direction is reassembled separately.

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
- `fragment_length` is 0 or above 60, or below 60 without END;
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
  progress when the request failed and the adapter can't tell how far it got,
  `write_count` is `0xffff`.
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

A channel handles one request at a time. Within a session, the host MUST NOT send
the next one until it has a valid response, or knows that the last request was
never fully delivered and that none of its frames can still arrive.

The channel is busy from the moment it has a complete request until its last
response frame is committed to the IN endpoint, the request is dropped, or the
session ends. The adapter MUST stop treating the channel as busy no later than
the commitment of that frame, before the host can receive it. A committed frame
is available for USB delivery without further firmware action. The adapter
preserves the ordering of response frames. While busy, it drops Output for that
channel without a response. The adapter never sends unsolicited messages.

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
hardware becomes unsafe while it waits.

A rejected request never touches the bus. Its response has zero counts and no
data. A request longer than `max_message_size` is dropped during reassembly, so
it gets no response at all.

### Status values

| Status | Meaning | Used by |
| --- | --- | --- |
| `0x00 OK` | Command completed | All |
| `0x01 MALFORMED` | Wrong length or reserved field | All |
| `0x03 UNKNOWN_COMMAND` | Command not assigned to this channel | Unassigned commands |
| `0x04 UNSUPPORTED` | Feature or setting not supported | All |
| `0x05 INVALID` | Invalid target, count or parameter | All |
| `0x06 LIMIT` | Count above an advertised limit | All |
| `0x07 BUS_BUSY` | Bus not free, so no START was sent | I²C transfer |
| `0x08 DUPLICATE` | `seq` matches the last answered request | All |
| `0x09 RESOURCE_BUSY` | Shared hardware not available in time | All |
| `0x0a CONTROLLER_INHIBITED` | Channel is inhibited | All |
| `0x0b CLOCK_NOT_SET` | Clock not set in this session | Transfer, exchange |
| `0x10 ADDRESS_NACK` | Address not acknowledged | I²C transfer |
| `0x11 DATA_NACK` | Written byte not acknowledged | I²C transfer |
| `0x12 ARBITRATION_LOST` | Lost control of the bus | I²C transfer |
| `0x13 BUS_TIMEOUT` | Stopped by a time limit or USB suspend | All |
| `0x14 BUS_ERROR` | Any other failure during execution | All |
| `0x15 INTERNAL` | Safe state not established; outcome unknown | All |

Other values are reserved. The number tells you how far the request got:

- **`0x01` to `0x0b`:** nothing happened on the bus.
- **`0x10` to `0x15`:** execution started. This includes setting up the
  controller, so the bus may or may not have been used.

**Safe state.** `0x10` to `0x14` also promise that the request has stopped, can't
resume, and no longer drives the bus: SDA and SCL are released, or the SPI clock
has stopped and every chip select is inactive. If the adapter can't guarantee
that, it MUST return `INTERNAL`. Otherwise it reports the first failure, so a
NACK followed by a failed STOP is still a NACK.

### Sequence numbers

`seq` matches a response to its request. It is never zero, and each request on a
channel MUST use a different value from the one before. Going from `0xffff` to 1
is fine.

The adapter remembers the last `seq` it answered with anything other than
`DUPLICATE`. A request that repeats it gets `DUPLICATE` and doesn't run. That
says nothing about the earlier request, which may have run.

### Time limits

For a complete request, the adapter MUST finish validation and prepare any
required response within `operation_ms` of accepting the END frame, provided the
session remains active, no System Reset is accepted, and no adapter-side
transport failure prevents the response. A short header or zero sequence ends
processing with a discard, not a response. This deadline covers validation,
waiting, execution, cleanup and response preparation; it excludes USB delivery.

A USB suspend does not turn a pre-execution request into an executed operation.
If suspend occurs before execution starts, the adapter MUST preserve the
unstarted request and its remaining deadline, and resume processing after
resume. It does not report `BUS_TIMEOUT` merely because no execution has begun.
Suspended time is counted as described in [Suspend and resume](#suspend-and-resume).

The adapter sets a cutoff early enough to leave time within `operation_ms` for
any cleanup and response preparation. It MUST choose its advertised limits,
accepted clocks and cutoff so that no valid I²C transfer or SPI exchange within
those limits reaches the cutoff before completing when there is no resource or
bus contention, target-induced delay, target-generated I²C address or data NACK,
bus or peripheral fault, or USB suspend. This includes time for adapter setup
and scheduling. The timing inequalities for [I²C](#i²c-info) and
[SPI](#spi-info) are necessary but do not by themselves establish that this
requirement is met. The cutoff is adapter-chosen and is not advertised
separately.

When the cutoff is reached, or an already executing operation is aborted, the
status depends on what the adapter was doing:

| Cutoff or abort while | Status |
| --- | --- |
| Waiting for shared hardware | `RESOURCE_BUSY` |
| I²C: waiting for a free bus | `BUS_BUSY` |
| Executing a command, except during I²C bus acquisition before START | `BUS_TIMEOUT` |
| Any of these, if a safe state can't be reached after execution started | `INTERNAL` |

Validation, cleanup and response preparation must still fit within the deadline.
Missing it during validation or preparation of a rejection violates the timing
requirement; it does not mean execution started or justify `BUS_TIMEOUT`.

The host uses a finite wait and allows at least `operation_ms` plus USB delivery
time before it treats a response as missing. Time spent in USB suspend does not
count toward the host's response wait.

### Valid responses

A response is valid if it matches the outstanding request's channel, `seq`,
`cmd` and `target`, its status is allowed for that command, and its length,
counts and data follow the rules. `UNKNOWN_COMMAND` is invalid for a command
assigned to that channel. For an unassigned command, only `DUPLICATE` and
`UNKNOWN_COMMAND` are valid statuses.

### Transport failures

A transport failure means the two sides may have lost step. It happens when:

- no valid response arrives in time;
- an Input frame or response is invalid, or nobody asked for it; or
- an interrupt endpoint halts.

It affects one channel, or all of them if an endpoint halted or the channel can't
be identified. An outstanding request is then **completion unknown**: it may or
may not have run, and the host MUST NOT resend it automatically. The host MUST
NOT use the channel again until a new session starts.

If the adapter can't process a channel's Output in order or deliver a complete
response, it sets state 1, then sends no Input and accepts no Output on that
channel until the session ends. This failure does not prevent Feature report
reads.

## Sessions and channel state

### USB sessions

A session starts when the adapter's interface becomes configured. An initial
`SET_CONFIGURATION` that configures the interface starts one session; it does
not also end that session. An active session ends on a USB reset, disconnect,
power loss, adapter restart, an accepted `SET_CONFIGURATION`, or an accepted
`SET_INTERFACE` for this interface, even if the current setting is selected.
If the interface remains configured, a new session starts at once; otherwise it
starts when the interface is configured again.

Every session starts fresh. Requests, partial messages and responses are gone, no
`seq` is remembered, counters are zero, and each channel is in state 3, or state
1 if it isn't safe to use.

**`session_id`** in INFO lets the host notice a new session. It is nonzero and the
same for every channel. While the adapter has power, it MUST differ from the
previous session's value. Values can repeat later, so an equal value doesn't
prove that the session is the same.

**Old traffic and ownership.** The adapter MUST NOT continue old work or send old
responses in a new session. Data messages don't carry `session_id`, so the
adapter can't recognise a request that was sent before the session changed: it
handles it like any other.

Before issuing writes, the host MUST have exclusive ownership of the interface.
Before using a channel stream, it MUST establish that earlier requests on that
stream cannot still execute or arrive, and earlier responses cannot be mistaken
for its own. This applies when taking ownership as well as when starting a
session. If it cannot establish this for the current session, it MUST establish
a new session and exclude old traffic before using that stream, or refuse to use
it. Rediscovery and a matching `session_id` alone do not establish it. These
checks do not prohibit independently tracked requests on other channels.
Requests left unanswered are completion unknown.

An exclusively owning host MAY issue an authorized System Reset to recover even
when earlier channel traffic has not been excluded. Here, authorized means
permitted by the host's own policy; OHBP does not authenticate or authorize the
host. Before doing so it MUST stop issuing channel Output and ensure that no
earlier System Reset write can still arrive; the rule against repeating a reboot
of uncertain acceptance still applies. Unresolved requests remain completion
unknown. After reboot, the host MUST exclude old traffic before using channel
streams in the new session.

When the host detects a session change, it stops using all channels, treats
unresolved requests as completion unknown, and repeats discovery before further
writes. It does not use a result from the old session to establish the new
session's state. An unexpected `CLOCK_NOT_SET`, or state 3 on a channel whose
clock was set in the expected session, is treated as a possible session change
and handled the same way. A matching `session_id` alone does not establish
continuity or exclude old traffic.

### Channel states

| State | Meaning | What it accepts |
| ---: | --- | --- |
| 0 | Ready | Everything |
| 1 | Inhibited: not safe or not ready to use | Channel reset, if safe to try |
| 2 | A channel reset is running | Nothing |
| 3 | Clock not set in this session, whatever `clock_hz` shows | Clock and channel reset |

Other values are reserved.

The adapter updates INFO before it sends the response:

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

After an `OK` clock or reset response, before the next request on that channel,
the host reads INFO and checks the expected `session_id`, state and committed
clock. If the session changed, it follows
[USB sessions](#usb-sessions); if the check cannot confirm the channel is ready
at the expected clock, it does not use the channel for bus work until recovered.

If a channel remains ready after a failure, later bus work still uses its
committed clock and correct routing. If the adapter cannot ensure this, it does
not start that work.

### Shared hardware

Channels may share a controller or pins. The adapter then runs their requests one
at a time, each with its own channel's clock and settings, and without causing
activity on another channel's bus.

If shared hardware becomes unsafe, every channel that uses it goes to state 1,
whatever the table above says, and waiting requests get `CONTROLLER_INHIBITED`.
Each channel then needs its own reset, which can't succeed until the hardware is
safe for all of them.

### Suspend and resume

Suspend doesn't end the session. State and unsent responses are kept; if the
adapter loses them, it MUST detach and reattach. The adapter MAY abort an
executing operation on suspend, with the status under [Time limits](#time-limits).
A bus operation is never paused: it either finishes or stops. Time spent executing,
cleaning up or preparing its response during suspend counts toward
`operation_ms`; other suspended time does not.

## Reset

A channel reset recovers one channel and keeps the session. A
[System Reset](#system-reset-report-0x02) reboots the whole adapter and starts a
new session. Neither undoes what happened on the bus, tells you how an unknown
request ended, or resets the attached devices.

### Channel reset

The request and response are 10 bytes with zero counts, and `target` is only
echoed. A reset is an ordinary request, so it can't interrupt work in progress.

`OK` means the channel is in its [safe state](#status-values) with its committed
clock back in effect. It doesn't mean the I²C bus is free. Counters are kept. If
an inhibited channel can't be reset safely, it returns `CONTROLLER_INHIBITED`.

Before the adapter sends the first frame of a reset response, INFO state MUST
be the final state 0, 1 or 3 described for that response. It MUST NOT publish a
ready reset response while INFO is state 2.

## Device Identity report `0x01`

Read-only Feature report:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x01` |
| 1 | 4 | `signature` | `4f 48 42 32` (`OHB2`) |
| 5 | 8 | `mcu_name` | Controller name |
| 13 | 8 | `board_name` | Board name |
| 21 | 1 | `protocol_version` | `0x02` |
| 22 | 1 | `firmware_major` | Firmware major |
| 23 | 1 | `firmware_minor` | Firmware minor |
| 24 | 1 | `firmware_patch` | Firmware patch |
| 25 | 1 | `i2c_count` | Number of I²C channels, 0 to 16 |
| 26 | 1 | `spi_count` | Number of SPI channels, 0 to 16 |
| 27 | 37 | `reserved` | Zero |

- `signature` identifies this layout, and `protocol_version` the protocol. Any
  incompatible change gets a new version, so a higher number doesn't mean
  compatible.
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

If step 1, 2 or 3 fails, this isn't a usable OHBP interface and the host MUST NOT
write to it. A channel with invalid INFO is not used, but the others are. If
channels show different `session_id` values, the session changed partway through
and discovery starts again. Discovery, including repeated attempts, has a finite
time limit; if it cannot establish a usable session, the host stops.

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

The adapter MUST stay detached long enough for the host USB stack to register
removal of the pre-reboot device before it enumerates the returning device,
provided the host and USB path remain operational. This doesn't require an
application-level removal notification. The time depends on the host and hub;
no universal detach interval is specified. The new session starts with `Ready`.
A completed write means that the reboot was accepted, not that it finished.

The host waits a finite time for the adapter to return. If acceptance of a
reboot write is uncertain, it MUST NOT repeat that write in the same session.
Before using a returned adapter, the host MUST establish that it is the intended
adapter; if it cannot, it stops.

## Channel INFO

I²C and SPI each have their own INFO layout, but share these rules. Only `state`,
`clock_hz` and the counters change during a session. INFO is valid only if:

- the report ID, `state` and reserved fields have defined values;
- `session_id` and `operation_ms` are not zero;
- `max_message_size` is 14 to 1022; and
- the extra checks for [I²C](#i²c-info) or [SPI](#spi-info) pass.

### Diagnostic counters

INFO has seven `u32` counters in this order. They are for debugging and don't
prove how a request ended.

| Counter | What it counts |
| --- | --- |
| `counter_resets` | Successful channel resets. Stops at `0xffffffff` |
| `counter_controls` | Clock and reset commands that started |
| `counter_transactions` | I²C transfers that tried to send START, or SPI exchanges that started, including setup |
| `counter_tx_bytes` | Data bytes confirmed written, without I²C address or SPI `fill` bytes |
| `counter_rx_bytes` | Data bytes received, without bytes that SPI throws away |
| `counter_faults` | Responses prepared with status `0x10` to `0x15`, even if USB never delivers them |
| `counter_discards` | Output reports, frames and messages dropped on this channel |

All except `counter_resets` wrap around. They start at zero in each session, and
a channel reset doesn't clear them.

If an invalid frame takes a partial message with it, `counter_discards` counts
both. It doesn't count a partial message replaced by a new START, a request
answered with an error, or anything cleared when a session ends.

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

**Clock stretching.** If `stretch_ms` is not zero, the adapter MUST allow a
device to stretch the clock for that long unless the adapter's
[cutoff](#time-limits) is reached first. It MUST give up with `BUS_TIMEOUT`
after `stretch_ms + 1 + floor(stretch_ms / 8)`, and MAY do so in between.
The cutoff can end a stretch before `stretch_ms`; the resulting status follows
the time-limit rules.

### I²C clock

You ask for an exact rate, and `OK` returns that same rate.

- Zero or above 1,000,000 Hz is `INVALID`.
- A rate the adapter can't produce, that fails the check above, or that cannot
  meet the [cutoff requirement](#time-limits) is `UNSUPPORTED`.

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
| `DATA_NACK` (writes only) | Less than requested, or `0xffff` | 0 |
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
- `max_exchange` is not zero;
- `max_write` is 1 to the smaller of `max_exchange` and `max_message_size - 11`;
- `max_read` is 1 to the smaller of `max_exchange` and `max_message_size - 10`;
- `0 < min_hz <= clock_hz <= max_hz`; and
- the largest exchange fits in the time limit at the lowest clock:
  `operation_ms * min_hz >= 8000 * min(max_exchange, max_write + max_read)`.

As with I²C, the last check is a minimum.

### SPI clock

You ask for a maximum rate. The adapter picks the highest rate it has that
doesn't exceed it, and `OK` returns that rate.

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

**Signals.** SCK rests at the CPOL level before the select is asserted and before
it is released. Each byte takes exactly eight clock cycles, with no extra edges
while the select is asserted. Data is sampled on the first edge of each cycle if
CPHA is 0, and on the second if CPHA is 1. The adapter presents each MOSI bit
on the opposite edge from its sampling edge, except that with CPHA 0 the first
bit is valid before the first edge. MOSI remains valid through each sampling
edge. Select timing and gaps between bytes depend on the board.

`OK` means the exchange finished and the select was released.

#### SPI errors

These add to the [general count rules](#counts-in-a-transfer-response):

- `write_count` counts write data only, not `fill`.
- In half duplex, any returned data means the whole write completed.
- In full duplex, a known `write_count` MUST be at least the smaller of the
  requested `write_count` and the returned `read_count`.
- If the exchange fails after the last byte, the received data is still returned.

## Changes from the current specification

This protocol isn't compatible with the
[current specification](../../spec/openhidbus-protocol.md). A host tells them
apart by `signature`. An adapter speaks only one of them at a time, and there is
no negotiation or translation.

| Area | Current specification | This proposal |
| --- | --- | --- |
| Signature and version | `OHBP`, major and minor | `OHB2`, one version byte |
| Device Identity | Has `device_uid` | No unique ID |
| INFO | Writable clock and reset, three counters, I²C `std_clocks` | Read-only, new layouts, seven counters, no rate list |
| Clock and reset | Feature writes | Channel commands |
| Sessions | Per-channel `epoch` | `session_id` in INFO; clock set in every session |
| Independent controllers | Must permit concurrent execution | Concurrency is optional; requests may wait or return `RESOURCE_BUSY` |
| System reboot | None | Report `0x02` |
| Message header | One-byte `seq` plus `epoch`; command and status share a byte; I²C and SPI differ | Two-byte `seq`; separate command and status; same 10 bytes for both |
| SPI lengths | One `count` with TX and RX flags | Two counts, a half-duplex bit and `fill` |
| Error responses | No data | Can include partial data |
| Unused frame bytes | Must be zero | Ignored |
| Fault counter | Excludes NACKs | Includes NACKs |

Status `0x02 STALE_EPOCH` is gone and stays reserved. `0x09 RESOURCE_BUSY` and
`0x0b CLOCK_NOT_SET` are new. `BUS_TIMEOUT` now applies only after execution has
started. The other statuses are unchanged.

## Security

OHBP has no access control, and the adapter can't tell programs apart. Any program
that can open the interface can drive the buses and reboot the adapter. Names,
serial numbers and other identity fields can be copied, so they prove nothing.

Both sides MUST treat incoming reports as untrusted, and check lengths, IDs,
counts, reserved fields and arithmetic before using them. Counters MUST NOT
reveal payload data or device addresses.
