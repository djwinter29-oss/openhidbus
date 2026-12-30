# OpenHIDBus protocol reference v1

OpenHIDBus Protocol (OHBP) is a vendor-neutral protocol for carrying I²C and
SPI transactions over USB HID. A host sends requests to an adapter, which
performs the transactions and returns the results.

The [host](openhidbus-host.md) and [device](openhidbus-device.md) guides offer
practical implementation advice.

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
- [I²C](#i²c), including [I²C INFO](#i²c-info)
- [SPI](#spi), including [SPI INFO](#spi-info) and [SET_CONFIG](#spi-configuration)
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
on the channels it wants, changes any [SPI settings](#spi-configuration) its
peripherals need, and begins transferring data.

**Wording.** Uppercase MUST, MUST NOT, SHOULD, SHOULD NOT and MAY follow
BCP 14 (RFC 2119 and RFC 8174). Layouts, assigned values and statements of
observable host or adapter behavior are also normative.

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

HID 1.11 section 7.2 requires devices to support
[`GET_REPORT`](https://www.usb.org/sites/default/files/hid1_11.pdf), but OHBP
requires the adapter to stall `GET_REPORT(Input)`. An OHBP adapter therefore
does not meet that HID requirement. This stall is part of OHBP, not an
implementation choice. OHBP supports `GET_REPORT` for Feature reports only.
OHBP has no control-endpoint path for channel responses; they are delivered
only through interrupt IN. Keeping one response path prevents control reads
from duplicating or reordering frames. This binding is intended for host
software that uses the interrupt endpoints for channel traffic; it does not
guarantee that every HID class client will avoid requesting Input reports.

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

![A message is split into HID frames, then validated and reassembled by the receiver.](../diagrams/protocol-hid-message-flow.svg)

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

![One 64-byte report with the channel ID, header 03 00 23, 35 message bytes and 25 unused bytes.](../diagrams/protocol-hid-single-frame-example.svg)

![Three 64-byte reports with the same channel ID: the first has header 01 00 3c and 60 message bytes; the second has header 00 01 3c and 60 message bytes; the third has header 02 02 0a, 10 message bytes and 50 unused bytes.](../diagrams/protocol-hid-three-frame-example.svg)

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
| [Set configuration (`SET_CONFIG`)](#spi-configuration) | — | `0x43` |

### Counts in a transfer response

These rules apply to I²C transfers and SPI exchanges:

- `OK` MUST return both requested counts in full, except for the explicit
  [count-prefixed read](#count-prefixed-read) and
  [read-direction probe](#read-direction-address-probe) forms.
- An error can return partial data. `read_count` says exactly how much, and the
  data is always the first bytes of the read, with no gaps. The adapter returns
  only bytes it received reliably.
- `write_count` covers only bytes confirmed on the bus. If the write was in
  progress when the request failed and the adapter cannot determine how many
  bytes were confirmed, `write_count` is `0xffff`.
- Otherwise a count never exceeds the request. An unused direction is zero.
  Request sentinels are decoded by the I²C transfer rules, not interpreted as
  numeric byte counts. A response never uses `read_count=0xffff`.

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

![Normal exchange: the host sends an Output request and validates the adapter's Input response. After a successful clock, channel reset or SET_CONFIG, it checks fresh INFO.](../diagrams/protocol-channel-request-response.svg)

Each channel handles one request at a time. During a session, the host MUST wait
for a valid response before sending the next request, except when it knows the
request was never fully delivered and no remaining frames can reach the adapter,
or the caller directs another operation after a [transport
failure](#transport-failures).

A channel is busy from the time the adapter has a complete request until it
commits the final response frame to the IN endpoint, drops the request, or the
session ends. The adapter MUST clear the busy state when it commits that final
frame, before the host can receive it, because USB can deliver a committed frame
without further firmware action. While a channel is busy, the adapter drops new
Output reports for it without replying. It keeps response frames in order and
sends no unsolicited messages.

**Execution** begins when the adapter starts to carry out a request that has
passed every [check](#checking-a-request), including controller setup. Checking
a request and waiting for shared hardware come before execution; waiting for a
free I²C bus is part of it.

![Request lifecycle: a short or zero-sequence request is discarded, another may be rejected or executed, and the host validates any response. A missing or invalid response may leave the outcome unknown.](../diagrams/protocol-channel-stream-lifecycle.svg)

### Checking a request

The adapter checks each request in this order and stops at the first match:

| Order | Problem | Result |
| ---: | --- | --- |
| 1 | Shorter than 10 bytes, or `seq` is zero | Dropped, no response |
| 2 | Same `seq` as the last answered request | `DUPLICATE` |
| 3 | Unknown command for this channel | `UNKNOWN_COMMAND` |
| 4 | Wrong length, reserved bit set, nonzero count in a clock, reset or SPI configuration request, or nonzero target in a SPI configuration request | `MALFORMED` |
| 5 | Invalid target, combination of counts, or parameter | `INVALID` |
| 6 | Feature or setting not supported | `UNSUPPORTED` |
| 7 | Count above an advertised limit, or SPI delays exceed the timing budget | `LIMIT` |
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
| `0x04 UNSUPPORTED` | Feature or setting not supported | Transfer, exchange, I²C clock, SPI configuration |
| `0x05 INVALID` | Invalid target, count or parameter | Transfer, exchange, both clock commands, SPI configuration |
| `0x06 LIMIT` | Count or SPI delay above its permitted limit | Transfer, exchange, SPI configuration |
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
| `0x16 COUNT_ERROR` | Target's count is zero or exceeds channel capacity | I²C count-prefixed read only |

Other values are reserved. When each status occurs:

- **Before execution:** `MALFORMED`, `UNKNOWN_COMMAND`, `UNSUPPORTED`,
  `INVALID`, `LIMIT`, `DUPLICATE`, `RESOURCE_BUSY`, `CONTROLLER_INHIBITED` and
  `CLOCK_NOT_SET`.
- **During I²C bus acquisition, before START:** `BUS_BUSY`. No bus transaction
  begins.
- **After execution begins:** `ADDRESS_NACK`, `DATA_NACK`, `ARBITRATION_LOST`,
  `BUS_TIMEOUT`, `BUS_ERROR` and `INTERNAL`, plus `COUNT_ERROR` once a target
  count was reliably received. The failure can happen during controller setup,
  so the bus may not have been used.

**Safe state.** Statuses `0x10` to `0x14` and `0x16` guarantee that the request
has stopped, cannot resume and has released the bus:

- **I²C:** the adapter has released SDA and SCL.
- **SPI:** the clock has stopped, every adapter-controlled chip select is
  inactive and, in three-wire mode, the shared data line is released. An
  externally controlled select is outside this guarantee.

If the adapter cannot guarantee this state, it MUST return `INTERNAL`.
Otherwise, it reports the first failure. For example, a NACK followed by a
failed STOP remains a NACK if the adapter then reaches the safe state.

### Sequence numbers

`seq` matches each response to its request. It MUST be nonzero. When the
previous request's `seq` is known, each request on a channel MUST use a
different value. After `0xffff`, the next value may be 1. If the previous
sequence is unknown, the first request can receive `DUPLICATE`.

The adapter remembers the last `seq` it answered with a status other than
`DUPLICATE`. If a request repeats that value, the adapter returns `DUPLICATE`
without running it. This result says nothing about whether the earlier request
ran.

### Time limits

The adapter MUST finish validating each complete request and prepare any
required response within `operation_ms` of accepting END. This covers
validation, waiting, execution, cleanup and preparing the response, but not USB
delivery. It applies while the session is active, no System Reset has been
accepted and adapter-side transport permits delivery. Short headers and zero
sequences get no response.

If USB suspends before execution, the adapter MUST keep the request and its
remaining time, and continue when USB resumes. It MUST NOT report `BUS_TIMEOUT`
solely because execution has not begun. [Suspend and
resume](#suspend-and-resume) says which suspended time counts.

**Cutoff.** The adapter stops work at an internal, unadvertised cutoff that
leaves time for cleanup and the response. It MUST choose its limits, accepted
clocks and cutoff so that every valid transfer or exchange, including setup and
scheduling, completes before the cutoff in the absence of:

- resource or bus contention;
- target delay, or a target-generated I²C address or data NACK;
- a bus or peripheral fault; and
- USB suspend.

The [I²C](#i²c-info) and [SPI](#spi-info) inequalities are necessary for this,
not sufficient.

When the cutoff is reached, or an already executing operation is aborted, the
status depends on what the adapter was doing:

| Cutoff or abort while | Status |
| --- | --- |
| Waiting for shared hardware | `RESOURCE_BUSY` |
| I²C: waiting for a free bus | `BUS_BUSY` |
| Executing a command, except during I²C bus acquisition before START | `BUS_TIMEOUT` |
| Any of these, if the adapter cannot reach a safe state after execution begins | `INTERNAL` |

Validating or rejecting a request too late violates the deadline. It does not
mean that execution began, and does not justify `BUS_TIMEOUT`.

**Host deadline.** The host chooses a finite deadline and MUST allow at least
`operation_ms` plus expected USB delivery time, excluding USB suspend. OHBP sets
no upper bound on delivery. If no valid response arrives in time, the host
treats it as a [transport failure](#transport-failures), even if delivery
remains possible. Expiry does not prove that the adapter missed `operation_ms`
or that the response will never arrive.

**Total wait limit.** Because the host deadline excludes USB suspend, it might
never expire if USB stays suspended. The host MUST also set a finite limit on the
total time it waits for each response, including suspended time. This limit MUST
be longer than the host deadline. Reaching it without a valid response is also a
[transport failure](#transport-failures). The host chooses the value.

A host that cannot detect USB suspend MAY use the total wait limit alone, without
a separate host deadline. The limit MUST still allow at least `operation_ms` plus
expected USB delivery time.

### Valid responses

A response must match the outstanding request's channel, `seq`, `cmd` and
`target`. Its length, counts and data must follow the command's rules. The
host MUST treat a response as a [transport failure](#transport-failures) if
its [status](#status-values) does not apply to the requested command.

### Transport failures

A transport failure means the host and adapter may be out of sync. It occurs
when:

- no valid response arrives before the host deadline, if used, or the total wait
  limit;
- an Input frame or response is invalid, or nobody asked for it; or
- an interrupt endpoint halts.

It affects one channel, or all channels if an endpoint halts or the host cannot
identify the channel. The outcome of an outstanding request is then **completion
unknown**: it may or may not have run. The host MUST report the failure and
MUST NOT automatically resend the request or reset the adapter. The host MUST
attempt to read INFO for an affected outstanding operation and report a failure
to read it. Before a later caller-requested operation, the host MUST validate a
fresh INFO snapshot and any known pending post-command INFO check. The caller
decides whether to request another operation or a reset.

INFO does not establish whether an unanswered operation ran, whether the
channel is idle, or whether earlier traffic is gone. State 0 means ready, not
necessarily idle: while the earlier request is busy, the adapter drops a later
request without a response, which may then time out.

A delayed response with mismatched correlation fields causes another transport
failure. One that matches the later request and passes its response checks may
be mistaken for the later response, including after sequence reuse: channel
messages carry no `session_id` or transaction-generation identifier. The
caller's decision to proceed does not synchronize the stream. The host MUST NOT
describe the outcome of an unanswered operation as known merely because INFO was
read or another operation succeeded.

If the adapter cannot process Output in order or deliver a complete response for
a channel, it sets that channel to state 1. Until the session ends, it sends no
Input and accepts no Output on that channel, but Feature report reads still
work.

## Sessions and channel state

### USB sessions

A session starts when the interface becomes configured. It ends on USB reset,
disconnect, power loss, adapter restart, or an accepted device-level
`SET_CONFIGURATION` request, including one that selects the current
configuration. An accepted `SET_INTERFACE` request for this interface also
ends the session, including one that selects the current alternate setting.
The initial `SET_CONFIGURATION` starts a session without also ending one. After
a session ends, a new one starts immediately if the interface remains
configured, or when it is configured again. A session change does not
cancel an [accepted System Reset](#system-reset-report-0x02).

Every session starts with:

- no outstanding requests, partial messages, responses or remembered `seq`
  values;
- all counters at zero;
- each channel in state 3, or state 1 if it is unsafe to use; and
- default SPI settings: the board's chip-select polarity, automatic select
  enabled, three-wire mode disabled and no requested delays. INFO reports these,
  with `0xff` for unsupported word delay.

**`session_id`** identifies the adapter's USB session: an unsigned 16-bit value
from 1 to 65535, with zero reserved. Device Identity holds it and every channel
INFO snapshot carries a copy. A channel reset does not change it.

While the adapter stays powered, including across MCU restarts, the value MUST
differ from the previous session's value. Values can be reused later, for
example when a counter wraps from 65535 to 1, so equal values do not prove that
the session is the same. Nothing need survive power loss, and the next power-up
may start at 1.

**Old traffic and ownership.** The adapter MUST stop old channel work and MUST
NOT send old responses in a new session. Messages carry no `session_id`, so
the adapter applies the new session's normal checks to a stale request unless
an accepted System Reset still requires it to drop Output.

Before writing, the host MUST exclusively own the interface. Earlier traffic
can include:

- earlier requests that could still arrive or execute; and
- earlier responses that it could mistake for its own.

Changing owners does not clear [channel restrictions or pending INFO
checks](#channel-states). Before sending the next request in the same session,
the host MUST validate the channel's eligibility and complete any known
outstanding check against the original expected values.
In particular, a mismatch already found after an SPI reset bars use for the
rest of the session, even if a later INFO shows state 0.

Rediscovery and matching IDs do not exclude old traffic. A new session stops
old adapter work and responses, but does not by itself exclude writes or Input
buffered by the host. A clean boundary also requires excluding that host-side
traffic. If earlier history is unavailable, the caller decides whether to
proceed or request a new session; neither choice alone proves synchronization.
Independently tracked requests on other channels may continue. Unanswered
requests have unknown outcomes.

An exclusive owner MAY use System Reset before excluding earlier channel
traffic, if its own policy allows; OHBP provides no authentication or
authorization. It MUST first stop channel Output and exclude earlier System
Reset writes, and MUST exclude old traffic before using the new session.
Outstanding requests remain completion unknown.

**SPI settings.** These apply to the whole channel, not to one chip select:

- **Polarity** must suit every peripheral wired to the channel's selects at the
  same time. Before any exchange in a session, the host MUST ensure that
  `cs_polarity_mask` is correct for all of them. It MUST NOT switch polarity
  between callers or peripherals. A wrong bit can leave one peripheral selected
  during an exchange with another.
- **Other settings** can differ between peripherals. Before every exchange, the
  host MUST ensure that they are the ones the caller expects for that
  peripheral.

If any setting is wrong, the host MUST first send
[`SET_CONFIG`](#spi-configuration) and confirm the result, or not send the
exchange. The adapter checks only the polarity of the select in use, so it
cannot detect other wrong settings.

The host MUST read the settings from INFO at the start of each session and after
taking over from another owner. After that, it may track them from its own
confirmed `SET_CONFIG` commands instead of reading INFO before each exchange.

**Session changes.** On detecting a session change, the host stops all channels,
reports unresolved requests as completion unknown and repeats discovery before
writing. Results from the old session say nothing about state in the new one.
Unexpected `CLOCK_NOT_SET`, or state 3 after the host set that channel's clock,
also indicates a possible change, even if the ID matches.

### Channel states

| State | Meaning | What it accepts |
| ---: | --- | --- |
| 0 | Ready | Everything |
| 1 | Inhibited: not safe or not ready to use | Channel reset, if safe to try |
| 2 | A channel reset is running | Nothing |
| 3 | Clock not set in this session, whatever `clock_hz` shows | Clock, channel reset and SPI configuration |

Other values are reserved. State 2 means that a reset is running, but unsafe
shared hardware can replace it with state 1 before the reset finishes. The
normal [busy-channel rules](#requests-and-responses) still apply.

After a host-detected transport failure, the host cannot infer the adapter's
state from the failure alone. A channel reset does not flush old traffic or
establish the outcome of an earlier operation. [Transport
failures](#transport-failures) covers the host's status check and adapter-side
failures.

For a synchronized state-1 channel, whether reset is safe to attempt depends on
the adapter's current hardware condition; INFO does not report that condition.
The adapter MUST NOT treat state 1 alone as proof that reset is safe, or return
`CONTROLLER_INHIBITED` solely because the channel is in state 1. It may return
that status before execution only when a board-specific safety condition
prevents it from starting recovery. If recovery is safe to attempt but shared
hardware is occupied, the adapter applies the normal
[`RESOURCE_BUSY`](#time-limits) rules. The host handles either pre-execution
result without inferring that the underlying bus is safe.

The adapter updates INFO before it sends the response. In the absence of a
later event, command results have these effects:

| Response | New state |
| --- | --- |
| Any command: `0x01` to `0x0b` | No change |
| Any command: `INTERNAL` | 1 |
| Transfer or exchange: `OK` | 0 |
| Transfer or exchange: `0x10` to `0x14` | 0. MAY be 1 if the committed clock, SPI settings or pin routing can't be confirmed |
| I²C count-prefixed read: `COUNT_ERROR` | 0. MAY be 1 if the committed clock or pin routing can't be confirmed |
| Clock: `OK` | 0 |
| Clock: `BUS_TIMEOUT` or `BUS_ERROR` | No change. MAY be 1 if the previous clock, SPI settings or pin routing can't be confirmed |
| SPI configuration: `OK` | No change |
| SPI configuration: `BUS_TIMEOUT` or `BUS_ERROR` | No change. MAY be 1 if the previous settings or pin routing can't be confirmed |
| Reset: `OK` | 0, or 3 if the clock hasn't been set in this session |
| Reset: `BUS_TIMEOUT` or `BUS_ERROR` | 1 |

After `OK` for a clock command, channel reset or [`SET_CONFIG`](#spi-configuration),
the host MUST read and check INFO before sending the next request on that
channel. It checks:

- the expected `session_id`, state and committed clock;
- after `SET_CONFIG`, that every SPI setting matches the accepted configuration;
  and
- after an SPI reset, that every SPI setting matches the value INFO reported
  before the reset.

If the session changed, it follows [USB sessions](#usb-sessions). It sends no
bus work until INFO confirms a ready channel with these values. If an SPI
setting differs after a successful reset, the adapter broke its reset guarantee:
the host leaves the channel unused for the rest of the session and does not
correct it with `SET_CONFIG`.

If the INFO read stalls, fails or times out, the command's `OK` still stands,
and the failed read is not by itself a transport failure. The host may read
again within a finite time limit, but sends no other request on that channel
until a read succeeds. If INFO then shows state 1, it may still try a channel
reset where that is safe. A disconnect still ends the session.

Where the table says MAY, the adapter chooses. It starts bus work only when it
can ensure the channel's committed clock, routing and SPI settings, including
after a failure that left the channel ready.

### Shared hardware

Channels may share a controller or pins. The adapter then runs their requests
one at a time, each with its own channel's clock and settings, and without
causing activity on another channel's bus.

If shared hardware becomes unsafe, every channel that uses it goes to state 1,
whatever the table above says, and waiting requests get `CONTROLLER_INHIBITED`.
Each affected channel needs its own reset, which succeeds only after the
hardware is safe for every channel that uses it.

**During a reset.** An unsafe event also puts the resetting channel in state 1
until the reset finishes. The reset MAY continue only while that is safe. To
succeed, it must then make the hardware safe for every dependent channel and
restore its own committed clock and any SPI settings. The event is not itself a
failure. If recovery fails, the reset returns `BUS_TIMEOUT` when stopped by the
cutoff or suspend, or `BUS_ERROR` when it gives up early, but `INTERNAL` if the
[safe state](#status-values) cannot be established.

**After a reset completes.** A later unsafe event replaces the final state with
1, even before the response is prepared or delivered. A successful reset still
returns `OK`, and the adapter sends an already-prepared response unchanged,
without delaying it for that event. `OK` reports that the reset completed, not
that the hardware is safe at delivery.

### Suspend and resume

Suspend preserves the session, channel state and unsent responses. An adapter
that cannot preserve them MUST detach and reattach.

The adapter MAY abort an executing operation on suspend; [Time
limits](#time-limits) gives the status. It either completes or stops a bus
operation, and never pauses one. Time spent executing, cleaning up or preparing
the response during suspend counts toward `operation_ms`. Other suspended time
does not.

**Resuming USB.** The host is responsible for resuming USB. While a request is
outstanding, it SHOULD keep USB active, or resume it to receive the response.
OHBP does not rely on USB remote wakeup. An adapter MAY support it, but the
host and adapter MUST NOT depend on it to deliver a response.

### Counters

Every channel INFO has six unsigned counters. They aid debugging; they do not
determine an outcome. `counter_controls`, `counter_faults` and
`counter_discards` wrap modulo 65536. `counter_transactions`,
`counter_tx_bytes` and `counter_rx_bytes` wrap modulo 4294967296. All start at
zero in each session, and a channel reset does not clear them. Differences
cannot reveal multiple wraps, so counters are neither lifetime totals nor
recovery proof.

**Controls.** When a clock, channel reset or SPI configuration command begins
execution, `counter_controls` increases by one, whether the command then
succeeds or fails. These commands never change `counter_transactions`. A
rejected command adds nothing. Completing a reset adds no second increment, and
there is no separate counter for successful resets.

**Transactions and faults.** The [I²C](#i²c-counter-rules) and
[SPI](#spi-counter-rules) rules define when a transaction counts. The INFO
tables list the fault statuses that count.

**Bytes.** When the adapter prepares a transfer or exchange response, it adds
the response `write_count` to `counter_tx_bytes`, unless that count is `0xffff`,
and `read_count` to `counter_rx_bytes`. Bytes not returned do not count. A later
delivery failure does not undo these increments. If no response is prepared,
including after an adapter-side transport failure, neither byte counter changes.

**Discards.** For Output with this channel's data report ID, `counter_discards`
adds one for:

- each report dropped before reassembly because its size is wrong, the channel
  is busy, or the channel had an [adapter-side transport
  failure](#transport-failures);
- each invalid frame during reassembly, plus one more if it also drops a partial
  message; and
- each reassembled request dropped for being shorter than 10 bytes or having
  `seq` zero, however many frames carried it.

A report with an unknown ID belongs to no channel and changes no counter. A
partial message replaced by a valid START or cleared by a transport failure, a
request answered with an error, and anything cleared when a session ends do not
count. Output dropped after the adapter accepts a
[System Reset](#system-reset-report-0x02) does not count either, whatever it
contains.

## Reset

A channel reset recovers one channel and keeps the session. A
[System Reset](#system-reset-report-0x02) reboots the adapter and starts a new
session. Resets affect protocol state only: they cannot undo bus activity,
resolve an unknown request outcome or reset attached devices.

### Channel reset

The request and response are 10 bytes with zero counts; the response echoes
`target`. A reset follows the normal request path and cannot interrupt work
already in progress. If the adapter cannot safely reset an inhibited channel, it
returns `CONTROLLER_INHIBITED`.

`OK` means the channel has reached its [safe state](#status-values) and its
committed clock is active again. An SPI reset also restores all committed SPI
settings, not the session defaults. The I²C bus may still be busy. A reset
preserves counters.

When execution begins, the adapter publishes state 2 before attempting recovery.
A rejection before execution leaves the state unchanged. Before sending the
first frame of the response, the adapter MUST publish the final state 0, 1 or 3
for that response. It MUST NOT publish a ready reset response while INFO is
state 2. If shared hardware became unsafe after the reset completed, state 1
[takes precedence](#shared-hardware).

## Device Identity report `0x01`

Read-only Feature report:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x01` |
| 1 | 4 | `signature` | `4f 48 42 31` (`OHB1`) |
| 5 | 1 | `protocol_version` | `0x01` |
| 6 | 2 | `session_id` | Source adapter-wide [USB session](#usb-sessions) ID, 1–65535; unchanged by channel reset |
| 8 | 8 | `board_name` | Board name |
| 16 | 8 | `mcu_name` | Controller name |
| 24 | 1 | `firmware_major` | Firmware major |
| 25 | 1 | `firmware_minor` | Firmware minor |
| 26 | 1 | `firmware_patch` | Firmware patch |
| 27 | 1 | `i2c_count` | Number of I²C channels, 0 to 16 |
| 28 | 1 | `spi_count` | Number of SPI channels, 0 to 16 |
| 29 | 35 | `reserved` | Zero |

The layout has no padding. The signature is a byte sequence, not a native `u32`.
Multi-byte numbers are little-endian.

**Session ID.** Reading `session_id` changes nothing. For example, in session
42, Device Identity and every channel INFO report 42. A channel reset leaves
them all at 42 and adds one to that channel's `counter_controls`. A new USB
session changes them all, under the [session rules](#usb-sessions). The ID is
not a unique adapter identifier and does not authenticate the adapter.

**Version.** `signature` identifies this layout, and `protocol_version`
identifies the wire protocol. The version is one unsigned byte: `0x00` is
reserved, `0x01` is this version, and `0x02..0xff` are reserved for future
versions. There is no major/minor split or negotiation. Hosts MUST accept only
versions they implement. Once a version is released, any incompatible change
requires a new version, and a higher number does not imply compatibility.

**Other fields.**

- Names are printable ASCII (`0x20` to `0x7e`), padded with zeros. All zeros
  means no name, and the host treats a malformed name as no name.
- Firmware version `0.0.0` means unknown. Names and firmware version do not
  indicate what the adapter supports.
- There is at least one channel.
- The adapter SHOULD have a unique USB serial string.

### Discovery

In every new session, before it writes anything, the host:

1. finds the application collection with Usage Page `0xFF4F` and Usage `0x4842`,
   containing Feature report `0x01`;
2. reads Device Identity and checks `signature`, then `protocol_version`, then
   the rest;
3. checks that the declared reports match the [Report IDs](#report-ids) and
   channel counts exactly;
4. reads and checks INFO for each channel; and
5. reads [System Reset](#system-reset-report-0x02) and checks that its status is
   `Ready`.

If step 1, 2 or 3 fails, the host MUST NOT write to the interface. In step 4,
the host validates each INFO before comparing session IDs. If any field is invalid
(including a zero `session_id`), it skips that channel and ignores its session ID.
Other channels remain eligible.

If any valid INFO has a different `session_id` from Device Identity, the host
MUST restart discovery before writing to the interface.

If step 5 returns `Rebooting`, a reboot is in progress and the adapter is dropping
Output. The host MUST NOT send channel Output. It waits for the adapter to return,
then restarts discovery. If the read fails or the report is invalid, the host MUST
NOT send channel Output until a later read returns a valid `Ready`.

Matching session IDs do not replace the [old-traffic and ownership
checks](#usb-sessions). Discovery has a finite time limit; if the host cannot
establish a usable session in time, it stops.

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

**Reconfiguration before detach.** Once accepted, the reboot takes precedence
over normal channel processing. A USB reset, `SET_CONFIGURATION` or
`SET_INTERFACE` still has its usual [session effects](#usb-sessions), but
cannot cancel, restart or delay the reboot. Until detach, even in an
intervening session, the adapter continues to drop Output and send no Input.
While report `0x02` is accessible, reads return `Rebooting` and writes stall.

If the host and USB path are operational, the adapter MUST stay detached long
enough for the USB stack to register removal of the old device before the
adapter enumerates again. The interval depends on the host and hub, so the
protocol sets no fixed duration. It does not require applications to be
notified.

The session after restart and reattachment starts in `Ready`. A completed
write confirms acceptance, not completion. The host waits a finite time for
the adapter to return. It MUST NOT resume channel traffic or infer reboot
completion solely from a new session or a changed `session_id`.

**Confirming completion.** After the write completes, a valid `Ready` read from
the same adapter proves that it has restarted, because every read between
acceptance and detach returns `Rebooting`. If acceptance is uncertain, `Ready`
proves nothing about that write: the adapter might never have accepted it.

If acceptance is uncertain, the host MUST NOT repeat the write in the same
session or replay it automatically in a later one. A new reboot request requires
authorization under the host's policy, exclusive ownership, stopped channel
Output, and proof that no earlier System Reset write can still arrive.

Before using the returning adapter, the host MUST confirm its identity. If it
cannot, it stops.

## I²C

### I²C INFO

Read-only Feature report `0x20 + 2i`:

| Report offset | Size | Field | Description |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | I²C channel `i` INFO: `0x20 + 2i` |
| 1 | 1 | `state` | Current [channel state](#channel-states); does not prove the stream is idle |
| 2 | 1 | `features` | Supported operations. Bit 0: ten-bit addresses. Bit 1: write-read. Bit 2: write-direction probe. Bit 3: count-prefixed read. Bit 4: seven-bit read-direction probe. Bits 5–7: reserved, zero |
| 3 | 1 | `topology` | `1`: single master; other values reserved |
| 4 | 2 | `session_id` | Copy of Device Identity's [adapter session ID](#usb-sessions); unchanged by channel reset |
| 6 | 2 | `max_message_size` | Maximum reassembled message bytes, including the 10-byte header |
| 8 | 4 | `clock_hz` | Committed bus clock, in Hz |
| 12 | 2 | `max_write` | Maximum numeric write-data count, in bytes; excludes address bytes |
| 14 | 2 | `max_read` | Maximum received-byte count; includes Count for count-prefixed reads |
| 16 | 2 | `stretch_ms` | Limit per continuous target clock stretch, in ms; `0`: no separate limit |
| 18 | 2 | `operation_ms` | [Request-processing deadline](#time-limits), in ms; excludes USB delivery |
| 20 | 2 | `counter_controls` | Clock/reset commands that began execution, successful or failed; counted once |
| 22 | 2 | `counter_faults` | Prepared execution-fault responses (`0x10`–`0x16`), even if delivery fails |
| 24 | 4 | `counter_transactions` | Transfers that sent START; excludes acquisition failures before START |
| 28 | 4 | `counter_tx_bytes` | Confirmed write bytes in prepared transfer responses; excludes addresses and unknown progress |
| 32 | 4 | `counter_rx_bytes` | Reliable returned bytes in prepared transfer responses; includes Count |
| 36 | 2 | `counter_discards` | Dropped Output reports, frames and messages; see [counting rules](#counters) |
| 38 | 26 | `reserved` | Must be zero |

The layout has no padding, and multi-byte numbers are little-endian.

Every I²C channel supports seven-bit addresses, writes and reads. During a
session, only `state`, `clock_hz` and the counters change; capabilities and
limits remain fixed. I²C INFO is valid only if:

- the report is exactly 64 bytes and its ID is `0x20 + 2i` for this channel;
- `state` has a defined [channel-state](#channel-states) value, and all reserved
  bits and bytes are zero;
- `session_id` and `operation_ms` are both nonzero;
- `max_message_size` is 14 to 1022;
- `topology` is 1;
- `max_write` and `max_read` are each 1 to `max_message_size - 10`;
- if feature bit 3 is set, `max_read` is at least 2;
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

Arithmetic in this check MUST NOT wrap: `operation_ms * clock_hz` can exceed 32
bits. Unsigned 64-bit arithmetic is sufficient.

For a count-prefixed read, use `min(256, max_read)`, including Count, as the
read count, never the sentinel. For a read-direction probe, both data counts are
zero, `address_bytes=1` and `conditions=2`. The inequality and the cutoff
guarantee apply to these worst cases too.

**Features.** Bits 3 and 4 are independent of each other and of bit 2.
Every [count-prefixed read](#count-prefixed-read) requires bit 3. Ten-bit
addressing also requires bit 0. Bit 1 is required only for a positive numeric
`write_count`; the ten-bit write header is not write data. The adapter advertises
either sentinel feature only if it can preserve its exact bus behavior and
failure cleanup.

**Bus acquisition.** Before the initial START, a low SCL or SDA keeps the bus
busy. If the adapter is still waiting for a free bus at the cutoff, it follows
the [`BUS_BUSY` rules](#time-limits). The `stretch_ms` limit applies only
after START.

**Clock stretching.** A stretch starts when the adapter releases SCL and an
external device holds it low, and ends when the adapter sees SCL high.
`stretch_ms` applies to each continuous stretch separately and excludes time
when the adapter itself drives SCL low.

For nonzero `stretch_ms`, the adapter MUST allow a stretch of that length unless
the adapter's [cutoff](#time-limits) comes first; the time-limit rules then give
the status. It MUST give up with `BUS_TIMEOUT` after
`stretch_ms + 1 + floor(stretch_ms / 8)`, and MAY do so in between.

#### I²C counter rules

These add to the shared [counter rules](#counters):

- A transfer counts in `counter_transactions` when START is sent. Bus
  acquisition that never sends START does not count.
- A count-prefixed read includes the reliable Count byte in `read_count`, and
  therefore in `counter_rx_bytes`.
- A read-direction probe counts as one transaction when START is sent, but adds
  no transmitted or received bytes.

### I²C clock

The host requests an exact rate. On success, the adapter returns that rate.

- A rate of 0 Hz or a rate exceeding 1,000,000 Hz is `INVALID`.
- For a rate from 1 to 1,000,000 Hz, the adapter returns `UNSUPPORTED` if it
  cannot produce the rate, if a supported transfer would fail the
  [timing inequality](#i²c-info) at that rate, or if the rate cannot meet the
  [cutoff requirement](#time-limits).

INFO doesn't list the supported rates, but the current `clock_hz` always works.

### I²C transfer

A response is `10 + response.read_count` bytes. Request counts use `0xffff`
as a sentinel for the two forms below. The adapter decodes sentinels before ordinary
length and count-limit checks; a sentinel is never an allocation size.

| `write_count` | `read_count` | Form | Request length |
| --- | --- | --- | ---: |
| `0..0xfffe` | `0..0xfffe` | Ordinary transfer or write-direction probe | `10 + write_count` |
| `0..0xfffe` | `0xffff` | Count-prefixed read | `10 + write_count` |
| `0xffff` | `0` | Read-direction address probe, no payload | 10 |
| `0xffff` | `1..0xffff` | Invalid combination, no payload | 10 |

Numeric counts must still fit the INFO limits; `0xfffe` is not a size guarantee.
For a count-prefixed read, only `write_count` is compared with a limit.

Each request is one complete bus transaction. For ordinary counts:

| `write_count` | `read_count` | Operation | On the bus (seven-bit) |
| ---: | ---: | --- | --- |
| >0 | 0 | Write | S, address-write, data, P |
| 0 | >0 | Read | S, address-read, data, P |
| >0 | >0 | Write-read (feature bit 1) | S, address-write, data, Sr, address-read, data, P |
| 0 | 0 | Write-direction address probe (feature bit 2) | S, address-write, P |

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

The limit row applies to numeric counts, not sentinels. A write and read share
one target. Arbitrary message lists, separate addresses per phase and
repeated START sequences beyond the defined transfer and ten-bit addressing
forms are not supported.

#### Count-prefixed read

`read_count=0xffff` requests a count-prefixed read:

- With `write_count=0` and a seven-bit target: S, address-read, Count, data, P.
- With `write_count=0` and a ten-bit target: S, write header, low address
  byte, Sr, read header, Count, data, P. The address bytes are not write data.
- With a positive numeric `write_count`: S, address-write, all supplied write
  bytes, Sr, address-read, Count, data, P.

Any numeric write length allowed by INFO is valid, including zero, not just 1.
Feature bit 3 is required, plus bit 1 for a preceding write and bit 0 for
[ten-bit addressing](#target-address).

Count is the target's unsigned 8-bit length `N`, 1–255, with
`N+1 <= max_read` including Count. The maximum data block is
`min(255, max_read-1)`, not a protocol-wide 32-byte limit.

The adapter obtains and validates Count within the same bus transaction, without
a host round trip or intermediate STOP:

- **Valid `N`:** it ACKs Count and every data byte except the last, which it
  NACKs before STOP. It MUST NOT clock data bytes beyond `N`.
- **Count of zero, or `N+1 > max_read`:** it NACKs Count, attempts STOP if it
  still controls the bus, and clocks no data bytes. It returns `COUNT_ERROR`
  once in the safe state, or `INTERNAL` if cleanup cannot establish it.

The first failure wins, except that an unsafe state always gives `INTERNAL`. An
adapter that cannot decide this ACK/NACK and termination behavior MUST NOT
advertise bit 3. It MUST NOT truncate, split or approximate a count-prefixed
read.

Response data starts with the reliably received Count byte, then the reliable
prefix of data bytes received. Response `read_count` includes Count and is
never the request sentinel:

| Result | Response counts and data |
| --- | --- |
| `OK` | Full numeric write count; `read_count=N+1`; exactly Count plus `N` data bytes; every address/write acknowledged and STOP completed |
| Pre-execution rejection or `BUS_BUSY` | Both counts zero; no data |
| `ADDRESS_NACK` or `DATA_NACK` | Zero read count; write progress follows the ordinary I²C error rules |
| `COUNT_ERROR` | Full numeric write count; `read_count=1`; data is the invalid Count |
| Other execution error | Write progress follows ordinary rules; reliable Count and partial data if available |

If any read byte is returned, the preceding write completed, and response
`write_count` equals the requested count. With a valid Count, a partial read
count is at most `N+1` and `max_read`, and stops at the first unreliable byte.
With an invalid Count, no data byte follows it, and the status is `COUNT_ERROR`
or `INTERNAL`. If Count was not reliably received, it is absent and another
execution error applies, such as `BUS_TIMEOUT` or `BUS_ERROR`. An unused write
direction is zero; otherwise `0xffff` in a response still means unknown write
progress.

#### Read-direction address probe

`write_count=0xffff`, `read_count=0` requests S, seven-bit address with R/W=1,
target ACK/NACK, P. It requires feature bit 4. The target must be `0x08..0x77`;
a ten-bit target for this form is `INVALID`. There are no payload bytes and
no data-byte clocks.

Every response has zero counts and no data. `OK` means the target acknowledged
and STOP completed; `ADDRESS_NACK` means it did not acknowledge. Other I²C
transfer statuses keep their meanings, but `DATA_NACK` and `COUNT_ERROR` do not
apply. A response with `write_count=0xffff` is invalid.

After ACK, a target may hold SDA low for its first data bit and prevent STOP.
Once the address has been ACKed or NACKed, the adapter returns:

| Address | STOP | Status if the adapter reaches the safe state |
| --- | --- | --- |
| ACK | Completes | `OK` |
| ACK | Fails before the cutoff | `BUS_ERROR` |
| ACK | Not complete at the cutoff, or stopped by a suspend abort | `BUS_TIMEOUT` |
| NACK | Completes or fails | `ADDRESS_NACK` |

If the adapter cannot establish the safe state, it returns `INTERNAL` in every
case.

Safe state here means the operation cannot resume and the adapter has released
its SDA and SCL drives; the target may still hold a line low, so the physical
bus need not be idle. The adapter MUST NOT clock data or attempt a bus clear.

**Stuck bus.** A target holding SDA low can block access to every target on
the bus even while INFO shows state 0. A later transfer returns `BUS_BUSY`
if the cutoff or a suspend abort stops it while waiting for a free bus before
START and cleanup is safe. The [usual time-limit rules](#time-limits) still
apply: a cutoff while waiting for shared hardware gives `RESOURCE_BUSY`, and
failure to establish safe state after execution begins gives `INTERNAL`.
No OHBP command or reset is guaranteed to free the bus.

A host issues this probe only when the caller explicitly asks for it, including
as part of a requested address scan. It MUST NOT reinterpret an empty read as a
probe or use a probe as a fallback. A probe can affect a peripheral and does
not prove its identity.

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

The count-prefixed and read-direction probe forms have the additional
response rules above. `COUNT_ERROR` applies only to count-prefixed reads.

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
| 0 | 1 | Report ID | SPI channel `i` INFO: `0x40 + 2i` |
| 1 | 1 | `state` | Current [channel state](#channel-states); does not prove the stream is idle |
| 2 | 1 | `features` | Supported transfers. Bit 0: LSB first. Bits 1–3: reserved, zero. Bits 4–7: SPI modes 0–3 |
| 3 | 1 | `config_features` | Configurable settings. Bit 0: CS polarity. Bit 1: automatic CS disable. Bit 2: three-wire mode. Bit 3: post-transfer delay. Bit 4: word delay. Bits 5–7: reserved, zero |
| 4 | 2 | `session_id` | Copy of Device Identity's [adapter session ID](#usb-sessions); unchanged by channel reset |
| 6 | 2 | `max_message_size` | Maximum reassembled message bytes, including the 10-byte header |
| 8 | 4 | `clock_hz` | Committed bus clock, in Hz |
| 12 | 4 | `min_hz` | Lowest supported and selectable bus clock, in Hz; the adapter MUST NOT select a lower rate |
| 16 | 4 | `max_hz` | Highest supported bus clock, in Hz |
| 20 | 2 | `max_write` | Maximum write-data count, in bytes; excludes `fill` |
| 22 | 2 | `max_read` | Maximum returned-byte count |
| 24 | 2 | `max_exchange` | Maximum bytes clocked in one exchange, including `fill` |
| 26 | 2 | `operation_ms` | [Request-processing deadline](#time-limits), in ms; excludes USB delivery |
| 28 | 1 | `cs_count` | Number of advertised chip selects, 1–8 |
| 29 | 1 | `cs_polarity_mask` | Committed polarity; bit `n` set means select `n` is active-high, otherwise active-low |
| 30 | 1 | `settings` | Committed settings. Bit 0: automatic CS disabled. Bit 1: three-wire enabled. Bits 2–7: reserved, zero |
| 31 | 1 | `word_delay_us` | Committed inter-word delay, 0–254 microseconds; `0xff`: unsupported |
| 32 | 2 | `post_transfer_delay_us` | Committed post-transfer delay, in microseconds; zero when unsupported |
| 34 | 2 | `counter_controls` | Clock/reset/configuration commands that began execution, successful or failed; counted once |
| 36 | 4 | `counter_transactions` | Exchanges that began execution, including controller setup |
| 40 | 4 | `counter_tx_bytes` | Confirmed write bytes in prepared exchange responses; excludes `fill` and unknown progress |
| 44 | 4 | `counter_rx_bytes` | Reliable returned bytes in prepared exchange responses; excludes discarded samples |
| 48 | 2 | `counter_faults` | Prepared SPI execution-fault responses (`0x13`–`0x15`), even if delivery fails |
| 50 | 2 | `counter_discards` | Dropped Output reports, frames and messages; see [counting rules](#counters) |
| 52 | 12 | `reserved` | Must be zero |

The layout has no padding, and multi-byte numbers are little-endian.

Every SPI channel supports MSB first, half duplex and full duplex in ordinary
four-wire mode. The board fixes how each chip select is wired. Polarity is
fixed unless `config_features` bit 0 permits changes. During a session, only
`state`, `clock_hz`, the counters, `cs_polarity_mask`, `settings`,
`post_transfer_delay_us` and supported `word_delay_us` change; capabilities and
limits remain fixed. SPI INFO is valid only if:

- the report is exactly 64 bytes and its ID is `0x40 + 2i` for this channel;
- `state` has a defined [channel-state](#channel-states) value, and all reserved
  bits and bytes are zero;
- `session_id` and `operation_ms` are both nonzero;
- `max_message_size` is 15 to 1022, so every channel can carry `SET_CONFIG`;
- at least one SPI mode is set;
- `cs_count` is 1 to 8, and `cs_polarity_mask` has no bits set at or above `cs_count`;
- `settings` bit 0 is clear unless `config_features` bit 1 is set, and
  `settings` bit 1 is clear unless `config_features` bit 2 is set;
- post-transfer delay is zero if `config_features` bit 3 is clear;
- `word_delay_us` is `0xff` if `config_features` bit 4 is clear, and is 0–254 otherwise;
- `max_exchange` is at least 1;
- `max_write` is 1 to the smaller of `max_exchange` and `max_message_size - 11`;
- `max_read` is 1 to the smaller of `max_exchange` and `max_message_size - 10`;
- `0 < min_hz <= clock_hz <= max_hz`;
- the largest exchange fits in the time limit at the lowest clock:
  `operation_ms * min_hz >= 8000 * min(max_exchange, max_write + max_read)`; and
- the committed delays also satisfy the delay inequality below.

**Delay inequality.** The delays must fit the [time limit](#time-limits) for
every otherwise valid exchange at `min_hz`. Let
`B = min(max_exchange, max_write + max_read)`, and let `W` be zero when word
delay is unsupported, otherwise `word_delay_us`:

```text
operation_ms * 1000 * min_hz
    >= 8000000 * B
       + (post_transfer_delay_us + (B - 1) * W) * min_hz
```

Arithmetic in both checks MUST NOT wrap. Unsigned 64-bit arithmetic is
sufficient. A host applies this check to the committed delays in
INFO, and the adapter applies it to the delays in a `SET_CONFIG` request. As
with I²C, the timing checks are minimums: setup, scheduling, cleanup and
response preparation also need time.

The adapter MUST reject a delay configuration with `LIMIT` before execution if
it cannot meet that guarantee. It MUST NOT shorten a requested delay or split
exchanges to make a configuration fit.

#### SPI counter rules

These add to the shared [counter rules](#counters):

- An exchange counts in `counter_transactions` when execution begins, even if
  controller setup fails before select assertion.
- A read-only exchange adds no transmitted bytes, because `fill` is not write
  data.
- Samples received beyond the requested read count are discarded and do not
  count in `counter_rx_bytes`.

### SPI configuration

`0x43 SET_CONFIG` atomically replaces the complete SPI configuration. Every SPI
channel accepts it, even with `config_features=0`.

**Encoding.** The request and `OK` response are 15 bytes; errors are 10 bytes
without payload. Counts and the request target are zero, and the response echoes
the target. `OK` returns the complete accepted payload:

| Message offset | Size | Field | Request and `OK` payload |
| ---: | ---: | --- | --- |
| 10 | 1 | `cs_polarity_mask` | Bit `n` set: select `n` active-high. Bits at or above `cs_count` are invalid |
| 11 | 1 | `settings` | Bit 0: automatic CS disabled. Bit 1: three-wire enabled. Bits 2–7: reserved, zero; same bit meanings as INFO |
| 12 | 2 | `post_transfer_delay_us` | Unsigned little-endian delay, 0–65535 microseconds |
| 14 | 1 | `word_delay_us` | Delay, 0–254 microseconds; `0xff` is invalid in a request |

Success replaces every field, including with explicit zeros. There is no update
mask or “keep previous” value: to change one field, the host supplies verified
current values for the others.

**Capabilities.** The five bits are independent. An unsupported field accepts
only its fixed value, so the supported fields can still be configured:

| `config_features` bit | Field when unsupported | Accepted request value |
| ---: | --- | --- |
| 0 | CS polarity | The board-fixed `cs_polarity_mask` reported by validated INFO |
| 1 | Automatic CS disable | `settings` bit 0 clear |
| 2 | Three-wire mode | `settings` bit 1 clear |
| 3 | Post-transfer delay | Zero |
| 4 | Word delay | Zero; INFO still reports `0xff` |

**Validation.** The adapter checks every field before changing any setting or
pin, in the [general validation order](#checking-a-request):

- `MALFORMED`: wrong length, reserved `settings` bits, nonzero counts or nonzero
  request target.
- `INVALID`: polarity bits outside `cs_count`, or word delay `0xff`, even if the
  feature is absent.
- `UNSUPPORTED`: any other value that an unsupported field does not accept.
- `LIMIT`: delays that exceed the [timing budget](#spi-info).

Every rejection leaves the complete committed configuration unchanged. The
adapter never silently ignores or approximates a field.

**Commit and failure.** Only `OK` commits new settings, and the adapter updates
INFO before sending it. INFO shows the complete old or new configuration, never
a mixture; the pins need not change simultaneously. On execution failure, INFO
keeps the previous configuration. The adapter MUST then establish the safe state
and restore the previous settings before later bus work, or return `INTERNAL` if
safety cannot be established.

`SET_CONFIG` preserves the committed clock and clocks no SPI data. It can run in
state 3, but does not make the channel ready or bypass inhibition. The ordinary
state, shared-hardware, deadline, suspend and transport-failure rules apply. It
[counts](#counters) as one control command, not one per field.

**Host checks.** The host validates the `OK` echo, then [checks INFO](#channel-states).
The clock and state stay unchanged absent a later event. Unsupported word
delay is zero in the response but `0xff` in INFO. A lost response leaves
completion unknown; the host MUST NOT retry automatically.

#### Chip-select polarity and disable

Let `valid_cs_mask = (1 << cs_count) - 1`, and let `asserted_mask` contain
the one selected line's bit, or zero while no line is selected. Driven physical
CS levels are:

```text
(~asserted_mask XOR cs_polarity_mask) AND valid_cs_mask
```

A mask bit set to 1 therefore means active-high. A polarity change applies only
when no exchange is active. It sets the new inactive levels without clock edges
and without intentionally asserting a select under the new polarity, but an
attached peripheral can still see the change as selection. The host MUST request
polarity changes explicitly, not as an implicit probe or recovery action.
Applying the polarity configured for the channel, or restoring settings that the
caller already chose, is an explicit request. The adapter advertises configurable
polarity only if the board and controller can apply it to every advertised select.

Each session starts with the board's default polarity. Until the host corrects
it, a peripheral with a different active level may already be selected.

With `settings` bit 0 set, `asserted_mask` stays zero throughout every exchange.
Clock and data still run, but the adapter drives all its selects inactive: it
neither tri-states them nor offers manual control. Chip-select validation,
including expected polarity, still applies. An externally controlled select is
outside the adapter's cleanup guarantee.

The adapter MUST deactivate its selects at the end of each exchange. If it
cannot guarantee release, it MUST return [INTERNAL](#status-values). No
setting holds a select across requests.

**Clock edges with automatic select disabled.** An externally selected device
sees every SCK edge. While automatic select is disabled, the adapter MUST NOT
generate SCK edges other than an exchange's data clocks, except to move SCK to
its idle level:

- before the first data clock, when the exchange's CPOL differs from the current
  SCK level; or
- after an aborted exchange or during a channel reset, when SCK stopped away
  from idle.

Each case adds at most one edge. OHBP provides no pause or notification
between idle alignment and data. If an externally selected peripheral needs
the first edge it sees to be a data edge, the host MUST refuse the exchange
unless either:

- SCK is known to match the requested CPOL before selection and stays there
  until data starts; or
- external hardware keeps the peripheral deselected through any alignment
  and selects it in time for the first data edge.

This check applies even on the first exchange with unknown SCK or when CPOL
changes. After an abort or channel reset, the external owner must deselect
the peripheral and repeat the check before reselecting it. On a session
change, keep it deselected until the host also restores the required settings.

#### Three-wire mode

The board defines and documents which pin is the shared bidirectional data line.
The host MUST NOT assume that three-wire mode connects MOSI and MISO. The adapter
advertises support only if the controller can switch direction safely for every advertised
SPI mode and bit order. Enabling or disabling the mode happens with selects
inactive and without SPI clocks.

| Exchange | Shared line |
| --- | --- |
| Write only | Driven |
| Read only | Released before the first clock edge; `fill` is present in the request but ignored |
| Both counts nonzero, half duplex | Driven for the write, then released before the first read clock edge, under the same select interval |
| Both counts nonzero, full duplex | `INVALID` before bus activity |

With both counts nonzero, the host MUST select half duplex. The adapter MUST NOT
drive the shared line during the read phase. It generates no extra turnaround or
dummy clocks, and there is no configurable turnaround delay; direction switching
must still obey any configured word delay. On completion or failure, the adapter
MUST release the line before preparing the response or accepting a later
request. If it cannot guarantee release, it MUST return [INTERNAL](#status-values).
The peripheral may still be driving it.

#### SPI delays

`post_transfer_delay_us` is 0–65535 microseconds and `word_delay_us` is 0–254
microseconds. Zero adds no requested wait; board-dependent signal timing still
applies. Delays are minimum waits, not exact times. The adapter MUST NOT round
down or ignore a nonzero accepted value.

**Word delay.** Each word is eight bits. The delay runs from the last clock edge
of each word to the first clock edge of the next, with SCK at CPOL. It also
applies between the last write byte and first read byte in a half-duplex
exchange, but not after the final byte. The select stays asserted unless
automatic select is disabled.

**Post-transfer delay.** After the final byte, SCK returns to CPOL and the delay
runs before select release and preparation of an `OK` response, even when
automatic select is disabled.

All waits must fit the operation deadline and cutoff. On failure or abort, the
adapter skips remaining waits and cleans up safely. Waiting generates no clocks.

**Not in this profile:** words other than eight bits, multi-segment
transactions, configurable select setup or inactive intervals, extra three-wire
turnaround delays or dummy clocks, dual/quad/octal transfers, ready handshake,
loopback and MOSI idle-level control. Packing data on the host does not change
eight-bit word boundaries or where word delays apply.

#### SPI configuration examples

These examples are informative. All counts and targets are zero. Assume a safe
channel with one select, all five configuration features and enough timing
budget.

- Set active-high polarity, disable automatic select, enable three-wire, and
  request 1000-microsecond post-transfer and 10-microsecond word delays:
  `04 00 43 00 00 00 00 00 00 00 01 03 e8 03 0a`. The `OK` response has
  identical bytes.
- Request the invalid word-delay sentinel:
  `05 00 43 00 00 00 00 00 00 00 00 00 00 00 ff`. The response is
  `05 00 43 05 00 00 00 00 00 00`, and no setting changes.

If word delay is unsupported, zero can succeed (response zero, INFO byte 31
`ff`), `1..254` gives `UNSUPPORTED`, and `0xff` gives `INVALID`.

### SPI clock

The host requests a maximum rate. The adapter selects its highest supported
rate at or below that limit and returns the selected rate on success.

- Zero is `INVALID`.
- A value below `min_hz` is `INVALID`. A value equal to `min_hz` is valid.
- `max_hz` or above selects `max_hz`.
- Asking for the current `clock_hz` keeps it.

INFO doesn't list the rates in between.

`min_hz` is the lower bound on every rate the adapter may select. A clock
command may lower the committed rate, but the selected rate MUST remain at
least `min_hz`.

### SPI exchange

One exchange asserts a chip select unless disabled, clocks the data, applies
the configured delays and releases the select if it was asserted.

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
[Three-wire mode](#three-wire-mode) changes the read phases.

These checks add to the [general validation order](#checking-a-request):

| Problem | Status |
| --- | --- |
| Unknown chip select, or both counts zero | `INVALID` |
| Three-wire mode with both counts nonzero and full duplex selected | `INVALID` |
| Mode or bit order not supported, or bit 11 doesn't match `cs_polarity_mask` | `UNSUPPORTED` |
| A count above its limit, or more bytes clocked than `max_exchange` | `LIMIT` |

**Signals.** SCK is at the CPOL level before the adapter asserts the select and,
on normal completion, again before it releases the select. Each complete byte
takes exactly eight clock cycles, with no extra edges while the select is
asserted. Without an asserted select, the rules for [automatic select
disabled](#chip-select-polarity-and-disable) apply instead.

Data is sampled on the first edge of each cycle if CPHA is 0, and on the second
if CPHA is 1. The adapter presents each transmitted bit on the opposite edge and
keeps it valid through the sampling edge. With CPHA 0, the first bit is valid
before the first edge. This applies to MOSI in four-wire mode and to the driven
write phase of the shared line in three-wire mode. Other select timing and gaps
between bytes depend on the board.

`OK` means the exchange and requested delays finished, all adapter-controlled
selects are inactive, and the shared data line is released in three-wire mode.

#### SPI errors

If the adapter aborts an exchange with the select asserted, it MUST stop
clocking, release the select, then restore SCK to the CPOL level. If SCK
stops away from idle, the adapter MUST NOT generate another edge while the
select is active. If automatic select is disabled, it MUST stop clocking and
then restore SCK to the CPOL level, which can add
[one edge](#chip-select-polarity-and-disable). The adapter MUST attempt this
cleanup even if it cannot guarantee the [safe state](#status-values). With
`INTERNAL`, the host cannot assume that SCK stopped, selects are inactive
or the three-wire line is released.

**Progress on abort.** The adapter counts a confirmed write byte, and returns a
reliably received byte in the requested prefix, from that byte's eighth data
sampling edge (edge 15 for CPHA 0, edge 16 for CPHA 1), not before.
An edge used only to restore SCK to idle never advances either count.
With CPHA 0, an abort between edges 15 and 16 of a one-byte full-duplex
exchange can report `write_count=1` and `read_count=1` without completing
the eighth cycle. Full counts do not imply `OK`.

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

[Counters](#counters) MUST count only the defined events. They MUST NOT encode
payload data or device addresses. With the same starting values and counted
events, changing the payload or address MUST NOT change the counter values.
Counters can still reveal traffic patterns. For example, a target that NACKs a
write can change the number of confirmed bytes.
