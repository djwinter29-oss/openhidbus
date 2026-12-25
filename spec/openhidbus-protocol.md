# OpenHIDBus Protocol (OHBP)

OpenHIDBus Protocol (OHBP) is a proposed open, vendor-neutral USB HID
protocol that lets host applications run I²C and SPI master transactions
through an adapter. It is not an officially recognised USB standard.
Project maturity is tracked in [Project status](../docs/status.md).

## Contents

1. [Overview](#overview)
2. [Reading the contract](#reading-the-contract)
3. [Report ID allocation](#report-id-allocation)
4. [Device Identity report](#device-identity-report-0x01)
5. [Messages and frames](#messages-and-frames)
6. [I²C channels](#i²c-channels)
7. [SPI channels](#spi-channels)
8. [Channel model](#channel-model)
9. [Transactions and recovery](#transactions-and-recovery)
10. [USB HID binding](#usb-hid-binding)
11. [Security considerations](#security-considerations)
12. [Conformance coverage](#conformance-coverage)
13. [Extending OHBP](#extending-ohbp) and
    [specification ownership](#specification-and-ownership)

Companion documents: the
[host implementation reference](openhidbus-host.md) and the
[device implementation reference](openhidbus-device.md).

## Overview

* An adapter exposes **one OHBP HID interface**. Feature report `0x01`,
  the [Device Identity report](#device-identity-report-0x01), gives the
  protocol version, identity and channel counts.
* Each I²C or SPI controller is a **channel** with two report IDs: an
  even Feature ID for INFO, clock and reset, and an odd data ID carrying
  fixed 64-byte frames as Output and Input reports. The I²C target
  address or SPI chip select travels inside the reassembled request.
* A request is one complete I²C transaction, with at most one write and
  one read phase, or one SPI exchange framed by one chip select. It may
  span multiple frames, but is validated and executed as one operation;
  its response is reassembled from frames.
* Each channel handles one request at a time; independent channels run
  concurrently.

This example shows a successful I²C channel 1 exchange, including the
initial reset and epoch confirmation. The full reset procedure and error
paths are defined below.

![Successful I²C channel 1 sequence: read INFO, reset and confirm the epoch, send request frames, and receive response frames](../docs/diagrams/ohbp-overview-sequence.svg)

All reports share one interrupt OUT endpoint, one interrupt IN endpoint
and the control endpoint, but each channel keeps its own request state.

## Reading the contract

**Requirement levels.** MUST and MUST NOT are requirements and
prohibitions. SHOULD and SHOULD NOT are recommendations that can be set
aside only with understood consequences. MAY denotes an option. These
uppercase terms follow RFC 2119 and RFC 8174.

**What is normative.** Layouts, numeric assignments and state transitions
are normative unless labelled example, rationale, implementation-specific
or open. An optional feature becomes binding when advertised. Examples do
not add requirements. The reasons behind key choices are collected in
the informative [design rationale](../docs/design-rationale.md).

**Encoding.**

* All numbers are unsigned little-endian. `u8`, `u16` and `u32` occupy 1,
  2 and 4 octets. `bytes[n]` is exactly n octets in transmission order.
* `0x` denotes hexadecimal. Bits are numbered from zero at the least
  significant bit.
* There is no alignment, no implicit terminator and no native structure
  layout.
* Layout tables use the columns Offset, Size, Field and Meaning. Offset
  and Size are in octets. A multi-octet numeric field is one unsigned
  little-endian integer of that size.
* Unassigned fields and bits are reserved: send zero and reject nonzero in
  the current design profile unless noted.

**Terms.** *Host* is the USB host application or library. *Adapter* or
*device* is the USB device implementing OHBP. *Target* is the I²C or SPI
peripheral.

| Term | Meaning |
| --- | --- |
| HID report | One 64-byte Feature, Output or Input report, including its report ID |
| Frame | One Output or Input report: the report ID, a three-byte frame header and a fragment |
| Fragment | The 1..60 meaningful message bytes carried by one frame |
| Message | The family request or response reassembled from one or more frames |
| Transaction | One physical I²C transaction or SPI exchange |

A request is *accepted for correlation* once it passes the shared
[acceptance checks](#request-acceptance), and *executed* once it reaches
the bus-operation step. Acceptance does not imply bus activity.

| Outcome | What is established |
| --- | --- |
| Not executed | The submitted operation did not start. |
| Successful | The adapter completed the requested bus sequence, not necessarily the target's internal work. |
| Execution failed | A bus or controller error ended execution with safe cleanup. [Progress](#progress-counts) may be known or unknown. |
| Completion unknown | The host cannot establish the final outcome, for example after losing a response. This does not imply failure or permit automatic replay. |

[Inhibition](#controller-state) concerns the controller's ability to start
new work, not the outcome of earlier work.

## Report ID allocation

| Report ID | Name | Type | Direction / access | Size including ID | Purpose |
| --- | --- | --- | --- | --- | --- |
| `0x00` | None | None | None | None | Unused; every OHBP report is numbered |
| `0x01` | [Device Identity report](#device-identity-report-0x01) | Feature | Device to host, control endpoint; read-only | 64 bytes | Protocol version, adapter identity, firmware and channel counts |
| `0x20 + 2i` | [I²C INFO](#i²c-info-capabilities) | Feature | Control endpoint; read, and write for the [clock setting](#i²c-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of I²C channel `i` |
| `0x21 + 2i` | [I²C data](#i²c-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | 64 bytes | One frame of a request or response message for I²C channel `i` |
| `0x40 + 2i` | [SPI INFO](#spi-info-capabilities) | Feature | Control endpoint; read, and write for the [clock ceiling](#spi-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of SPI channel `i` |
| `0x41 + 2i` | [SPI data](#spi-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | 64 bytes | One frame of a request or response message for SPI channel `i` |

* `i` is the zero-based channel number within its family, `0..15`; OHBP
  supports at most 16 channels per family. Only channels advertised by the
  [Device Identity report](#device-identity-report-0x01) exist: I²C `i`
  below `i2c_count` and SPI `i` below `spi_count`.
* Each family owns a 32-ID block aligned to `0x20`: I²C `0x20..0x3F` and
  SPI `0x40..0x5F`. In each pair the even ID is the channel's Feature
  report and the odd ID its data report, declared once as Output
  (requests) and once as Input (responses). A response uses the data ID
  of its request.
* A device MUST NOT declare any other report ID, and hosts MUST NOT use or
  infer functionality from one. No other ID is assigned; a future bus
  family would take its own block from `0x60..0xFF` through a
  specification change, see [Extending OHBP](#extending-ohbp). The
  allocation is required for this profile but is not a globally unique
  USB assignment.
* Every report has 63 data bytes after the ID.
* All usages are on HID Usage Page `0xFF4F`; see the
  [USB HID binding](#usb-hid-binding).

For example, an adapter with two I²C controllers and one SPI controller
declares:

| Channel | Feature | Data (Output and Input) |
| --- | --- | --- |
| Adapter | `0x01` Device Identity | None |
| I²C 0 | `0x20` | `0x21` |
| I²C 1 | `0x22` | `0x23` |
| SPI 0 | `0x40` | `0x41` |

### Accessing Feature reports

Feature reports travel only through the default control endpoint, as HID
class requests with `wIndex` equal to the OHBP interface number and
`wLength=64`, which hosts MUST use:

| Request | `bmRequestType` | `bRequest` | `wValue` |
| --- | --- | --- | --- |
| `GET_REPORT` | `0xA1` | `0x01` | `0x0300` plus the report ID, for example `0x0322` for I²C 1 |
| `SET_REPORT` | `0x21` | `0x09` | `0x0300` plus the report ID |

* The 64 bytes are the report ID followed by 63 data bytes. Field offsets
  count from the first data byte; the ID is transport framing, not a
  field.
* A Feature report carries no command, transaction ID or fragmentation.
* **Request shape.** A `GET_REPORT(Feature)` with `wLength >= 64`
  returns 64 bytes; if `wLength > 64`, end the data stage with a
  zero-length packet (USB 2.0 §5.5.3). Stall, with no other effect:
  * `GET_REPORT(Feature)` with `wLength < 64`;
  * `SET_REPORT(Feature)` with `wLength != 64`;
  * any Feature request whose report ID is neither `0x01` nor an
    advertised channel's Feature ID (including data IDs like `0x21`);
  * `SET_REPORT(Feature)` whose byte 0 differs from the low byte of
    `wValue`.
* **Reads.** Answer reads at any time, including during active transfers
  or resets. A read is a snapshot: it MUST NOT touch any bus, consume a
  response, alter ID history, extend a deadline or wait for work.
* **Timing.** Answer or stall every Feature request promptly without
  waiting for bus work, reset completion or Input delivery; devices
  SHOULD meet USB 2.0 §9.2.6.4 standard-request limits.
* **Writes.** Device Identity (`0x01`) is read-only; stall every write
  to it. Channel Feature writes follow
  [channel Feature writes](#channel-feature-writes). Rejecting a write
  stalls the control request without state change or a response report.

## Device Identity report `0x01`

Feature report `0x01` gives the protocol version, adapter identity,
firmware version and the number of channels of each family. Read it as
described in [Accessing Feature reports](#accessing-feature-reports). It
is read-only: a device stalls every write to it.

### Device Identity layout

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 4 | `signature` | Fixed protocol signature `OHBP` |
| 4 | 8 | `device_uid` | Adapter unit identifier |
| 12 | 1 | `protocol_major` | Implemented protocol major |
| 13 | 1 | `protocol_minor` | Implemented protocol minor |
| 14 | 1 | `firmware_major` | Firmware major |
| 15 | 1 | `firmware_minor` | Firmware minor |
| 16 | 1 | `firmware_patch` | Firmware patch |
| 17 | 16 | `mcu_name` | Controller name, informational |
| 33 | 16 | `board_name` | Board name, informational |
| 49 | 1 | `i2c_count` | Number of I²C channels |
| 50 | 1 | `spi_count` | Number of SPI channels |
| 51 | 12 | `reserved` | Zero |

**`signature`** MUST be ASCII `OHBP` (`4f 48 42 50`) on every adapter.
It confirms the protocol after the
[descriptor fingerprint](openhidbus-host.md#identifying-an-ohbp-interface)
matches; vendor and model identification stay with the USB VID/PID and
strings.

**`device_uid`** is a stable, opaque 8-byte identifier of this adapter
unit, for example a silicon unique ID. All zero means unavailable.

* A longer source identifier MUST be reduced to 8 bytes by a fixed
  implementation-specific method.
* Adapters SHOULD also report it as 16 uppercase hexadecimal characters,
  in transmission order, in their USB serial string.
* It is neither authenticated nor guaranteed globally unique, so hosts
  MUST NOT group or select ambiguous adapters by `device_uid` alone.

**`protocol_major`** and **`protocol_minor`** are separate octets
representing the one protocol version the device implements, for example
`00 02` for OHBP 0.2; see [protocol versions](#protocol-versions).
Report ID `0x01`, its 64-byte size, `signature` at offsets 0..3, and these
version fields at offsets 12..13 are permanent across every major version.
The Device Identity reserved bytes at offsets 51..62 remain reserved in
0.2.
They let a host identify an unsupported version before interpreting any
other Device Identity or INFO field. Assigned fields never move or change
meaning within a major version.

**`firmware_major`**, **`firmware_minor`** and **`firmware_patch`** are
separate octets: `01 02 03` denotes 1.2.3, while `00 00 00` means
unavailable. Together they are diagnostic only, never a compatibility or
feature test.

**`mcu_name`** and **`board_name`** are informational firmware text, for
example `RP2040` and `Pico`.

* Printable ASCII (`0x20..0x7E`), NUL-padded (`0x00`) to 16 bytes; a
  16-character name has no NUL, and all zero means unavailable.
* Every byte before the first `0x00` MUST be `0x20..0x7E`, and every
  byte after it MUST be `0x00`. Hosts MUST reject a malformed name field
  without invalidating the rest of the Identity report.
* Hosts MUST NOT select features, behaviour or compatibility from these
  names; capabilities come only from channel INFO.

**`i2c_count`** and **`spi_count`** are each 0..16; they determine the
[report IDs](#report-id-allocation) in use.

* Channel numbers are dense from zero within each family.
* An adapter MAY have zero channels of either family but MUST have at
  least one channel in total.
* The counts and the physical bus behind each channel number MUST stay
  stable across reconnects while the adapter configuration is unchanged.

**Reserved bytes.** Devices MUST send them as zero. Later minors may
assign them only as the [layout extension policy](#layout-extension-policy)
allows.

## Messages and frames

How requests and responses are carried. The I²C and SPI chapters define
the message contents.

### Data reports

Every request and response is one logical message, carried in one or more
[frames](#frame-and-message-sizes). The report ID names the channel;
Output carries requests and Input carries responses.

* **Whole messages only.** A receiver MUST NOT execute a request or accept
  a response until its END frame completes the message.
* **Ordering.** Frames of one message MUST be sent in index order, with no
  other message on that channel and direction between them. Frames of
  different channels MAY interleave.
* **Offsets.** The [I²C](#i²c-data-report) and [SPI](#spi-data-report)
  layouts count from the first message byte, excluding the HID report ID
  and frame header.

**`id`** (offsets 0..4) is the [transaction ID](#transaction-ids).

**`cmd`** (offset 5) is the family's command in a request and the
[result status](#results) in a response.

**Message length.** A message is its fixed header (12 bytes for I²C, 10
for SPI) plus the payload set by its counts and directions. It has no
padding.

* A message shorter than its fixed header cannot be answered: discard it
  without a response or ID record.
* A request with a complete header but the wrong length returns MALFORMED
  at the family's shape check. This includes a message cut short by an
  early END, which the frame layer cannot detect.
* A response with the wrong length is invalid.

**Echoed fields.** Every response, including a rejection, echoes `id` and
request offsets `6..7` (I²C `address`; SPI `flags` and `cs`) exactly as
received. A pre-execution rejection has zero counts and no `data`.

**Response correlation.** The host first validates and reassembles frames
for an advertised Input report ID. A complete message must contain at
least the five-byte `id`; otherwise it is invalid. The host MUST discard
a complete message whose `epoch` differs from the one it last confirmed
for that channel, without comparing its body or echoed fields with the
current request. A message with the confirmed epoch but another `seq`
cannot answer the current request; discard it and report a possible
ownership or device fault while continuing to wait.

Only after matching the report ID and `id` to an outstanding request does
the host validate the complete response, including its length, status,
echoed fields and counts against that request. A STALE_EPOCH response
echoes the request's `epoch`, so it still matches. Invalid framing or a
message too short to identify follows [host recovery](#input-transfers).
See
[validating a response](openhidbus-host.md#validating-a-response).

Frames carry no version or direction field. The version comes from
[Device Identity](#device-identity-report-0x01) and the direction from the
HID report type.

### Frame and message sizes

This section owns all frame and message-size rules.

Every frame is one 64-byte data HID report. The report has one report-ID
byte followed by the 63-byte frame body below. Table offsets exclude the
report ID:

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `flags` | Bit 0 START, bit 1 END; bits 2..7 zero |
| 1 | 1 | `fragment_index` | 0 on the first frame, then increments by one |
| 2 | 1 | `valid_length` | Meaningful bytes in `fragment_data`, 1..60 |
| 3 | 60 | `fragment_data` | Next message bytes, then zero padding |

START marks the first frame and END the last; a one-frame message sets
both. Every frame except the last carries 60 message bytes. A fixed size
costs padding on short messages, but keeps report boundaries and
reassembly simple.

A frame is **invalid** if any of these holds:

* a reserved flag bit is set;
* `valid_length` is 0 or above 60, or is below 60 without END;
* START is set with a nonzero index, or clear with index 0;
* any byte after `valid_length` is nonzero.

#### Reassembly

A receiver keeps at most one partial message per channel and direction. A
partial message has no bus effect.

| Received | Action |
| --- | --- |
| Valid START frame within capacity | Drop any partial message and begin a new one; it is complete if END is set. Work already accepted is unaffected. |
| Valid frame with the next expected index, within capacity | Append it; the message is complete if END is set. |
| Continuation frame with no partial message | Discard the frame. |
| Invalid frame, unexpected index, `total > max_message_size`, or `total == max_message_size` without END | Discard the frame and any partial message. |

A frame is *within capacity* when the cumulative message length `total`
satisfies `total <= max_message_size` with END set, or
`total < max_message_size` without END (because every following frame
adds at least one byte). A channel reset or USB session end also drops
the partial message. There is no assembly timer: if END never arrives,
the partial message stays in its buffer until one of these events or a
valid START.

`fragment_index` gives the order of frames, not which message they belong
to. Before replacing a partial request, a host MUST follow
[abandoning a message](#output-frames). Input needs no such rule: it
arrives in order, so an old continuation cannot follow a new START.

#### Message capacity

`max_message_size` is a channel's largest reassembled message, excluding
report IDs and frame headers. It applies to requests and responses.

```text
I²C: 13 <= max_message_size <= 1022
     max_write    <= max_message_size - 12
     max_read     <= max_message_size - 12
SPI: 11 <= max_message_size <= 1022
     max_exchange <= max_message_size - 10
Frames per message = ceil(message_length / 60), at most 18
```

* The 1022-byte ceiling is a profile choice (preserving 1010-byte I²C
  and 1012-byte SPI payloads), not a limit of `fragment_index`.
* Each channel's value is independent and static for a USB configuration.
  Firmware SHOULD choose the smallest value that fits its transactions.
  When `max_message_size <= 60`, every accepted frame sets both START
  and END, so no multi-frame reassembly state is needed.
* **Oversized requests.** A request above `max_message_size` is discarded
  during reassembly and gets no response. LIMIT is returned only when the
  message fits `max_message_size` but a count exceeds its advertised
  limit. Hosts MUST check limits before sending and MUST NOT rely on
  LIMIT.
* **Device memory.** Multi-frame channels need bounded storage for the
  incomplete Output message and may need separate active request/response
  storage while USB delivery is pending. Implementations may reuse one or
  more buffers, provided each channel's response and transaction state
  remain independent. As an upper-bound example, one 1022-byte Output
  assembly buffer plus one 1022-byte active transaction buffer per channel
  is about 64 KB across 32 channels. A separate response buffer, if used,
  adds an implementation-dependent amount. These figures are examples,
  not allocation requirements.
* Implementations MUST use bounded buffers and check lengths before
  copying.

## I²C channels

An I²C channel represents one controller and one physical bus. I²C
channel `i` uses Feature report `0x20 + 2i` for its
[INFO](#i²c-info-capabilities), [clock](#i²c-channel-configuration) and
[reset](#channel-reset), and data report `0x21 + 2i` for
[I2C_TRANSFER](#i2c_transfer-0x20), its only command.

### I²C INFO capabilities

Read Feature `0x20 + 2i` as described in
[Accessing Feature reports](#accessing-feature-reports).

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `features` | Optional capability bits |
| 1 | 1 | `controller_state` | 0 operational, 1 inhibited, 2 resetting; see [controller state](#controller-state) |
| 2 | 2 | `max_write` | Largest write length in bytes, positive |
| 4 | 2 | `max_read` | Largest read length in bytes, positive |
| 6 | 2 | `operation_ms` | Nonzero [execution deadline](#deadlines) of one transaction, in milliseconds |
| 8 | 2 | `max_message_size` | Maximum reassembled message length, excluding HID report ID and frame headers |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 4 | `reset_epoch` | Number of completed [channel resets](#channel-reset) in this USB session |
| 15 | 1 | `reserved` | Zero |
| 16 | 4 | `clock_hz` | Current nominal clock in Hz, 1..1000000; [writable](#i²c-channel-configuration) |
| 20 | 1 | `std_clocks` | Standard clocks the channel always accepts |
| 21 | 1 | `topology` | 1: single master; other values reserved |
| 22 | 2 | `stretch_ms` | Clock-stretch limit in milliseconds; 0 means none |
| 24 | 16 | `reserved` | Zero |
| 40 | 12 | diagnostics | [Channel diagnostics](#channel-diagnostics) counters |
| 52 | 11 | `reserved` | Zero |

**`max_message_size`** is a positive static capability; see
[message capacity](#message-capacity).

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | Ten-bit addressing |
| 1 | Write-read with repeated START |
| 2 | Address probe |
| 3..7 | Reserved, zero |

Seven-bit addressing, write and read are mandatory. Advertised bits
combine as described in the [shared discovery rules](#discovery-rules-for-both-families):
bits 0 and 2 include ten-bit probing, and bits 0 and 1 include ten-bit
write-read.

**Not in this profile:** general call, START byte, High-speed and Ultra
Fast-mode, SMBus block transfers and PEC, more than two segments,
multi-master buses and bus clearing; see
[open questions](../docs/open-questions.md).

I²C INFO describes adapter/controller capability and state. Even with
`controller_state` 0, physical bus acquisition can fail with `BUS_BUSY`;
INFO cannot claim that a target is present, healthy or has released the
bus.

**`max_write`** and **`max_read`** fit one reassembled message; see
[transaction limits](#i²c-transaction-limits). A combined transfer uses
them independently; their sum is not a limit.

**`std_clocks`** lists standard rates that a clock write MUST accept
while the channel is Idle and operational. Each listed rate MUST satisfy
the [execution budget](#execution-budget). Rates not listed MAY still be
accepted; a host learns that only by writing them. The current
`clock_hz` need not be listed.

| Bit | Rate |
| ---: | --- |
| 0 | 10000 Hz |
| 1 | 100000 Hz |
| 2 | 400000 Hz |
| 3 | 1000000 Hz |
| 4..7 | Reserved, zero |

**`topology`** MUST be 1 (single master). Value 0 is reserved for a
later multi-master profile; a device MUST NOT expose a shared or unknown
bus as a channel. The adapter cannot verify wiring—a wrong claim
surfaces as ARBITRATION_LOST or BUS_BUSY.

**`stretch_ms`**, if nonzero, is the per-stretch timeout in
milliseconds. Before the [abort cutoff](#deadlines), the device tolerates
a continuous stretch up to `stretch_ms` and aborts one exceeding
`stretch_ms + 1 + stretch_ms / 8` ms (integer division, evaluated in at
least 32-bit arithmetic; max 73727 ms) with BUS_TIMEOUT. See the
[design rationale](../docs/design-rationale.md#clock-stretch-tolerance)
and [clock-stretch timing](openhidbus-device.md#clock-stretch-timing).

* The abort cutoff always takes precedence and may end a shorter stretch
  with BUS_TIMEOUT.
* `stretch_ms` MUST NOT exceed `operation_ms`. When nonzero, devices
  SHOULD size `operation_ms` to fit one `stretch_ms` stretch, the
  nominal maximum transfer and cleanup before the cutoff.
* Zero disables per-stretch timing; only the abort cutoff bounds it.

**Validity.** I²C INFO that violates any constraint in this section,
its [transaction limits](#i²c-transaction-limits) and
[execution budget](#execution-budget), or the
[shared discovery rules](#discovery-rules-for-both-families) is invalid.

### Unassigned-profile proposal: I²C INFO and byte counters

This section is an incomplete proposal for a future profile, **not part of
OHBP 0.2**. It does not assign a version or signature or authorize using
reserved 0.2 bytes. The revised identity, stream clock and reset commands,
and reset-epoch confirmation still require specification. Peers must use
matching, assigned profiles; there is no version negotiation.

The proposed I²C INFO is a read-only 64-byte Feature report. Unlike the
0.2 tables, offsets here include the report ID. Integers remain unsigned
little-endian.

| Report offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `0x20 + 2i` |
| 1 | 1 | `features` | I²C capability bits as in 0.2 |
| 2 | 1 | `state` | Channel state as in 0.2 `controller_state` |
| 3 | 1 | `topology` | Single-master topology as in 0.2 |
| 4 | 2 | `max_write` | Maximum write data length |
| 6 | 2 | `max_read` | Maximum read data length |
| 8 | 2 | `max_message_size` | Maximum message length, excluding report ID and frame headers |
| 10 | 4 | `clock_hz` | Current nominal clock in Hz |
| 14 | 2 | `stretch_ms` | Per-stretch timeout in milliseconds |
| 16 | 2 | `operation_ms` | Execution deadline and START-triggered cleanup bound in milliseconds |
| 18 | 4 | `counter_resets` | Completed reset count; stream confirmation unresolved |
| 22 | 4 | `counter_transactions` | Best-effort count of requests that reached execution |
| 26 | 4 | `counter_tx_bytes` | Best-effort count of confirmed I²C write data bytes |
| 30 | 4 | `counter_rx_bytes` | Best-effort count of confirmed I²C read data bytes |
| 34 | 4 | `counter_faults` | Best-effort count of executed requests answered `0x12..0x15` |
| 38 | 4 | `counter_discards` | Best-effort count of selected discarded Output reports, frames and messages |
| 42 | 22 | `reserved` | Zero |

Both byte counters are proposed as mandatory read-only diagnostics in this
INFO layout; no additional capability bit is assigned. They count I²C data
bytes, including register offsets, but not address bytes or HID framing:

* `counter_tx_bytes` counts data bytes acknowledged by the target.
* `counter_rx_bytes` counts complete received data bytes, including the
  final byte when the controller sends NACK.
* Counts may include confirmed progress on failed, aborted or superseded
  operations. Unknown progress must not be estimated or counted twice.
  An implementation may miss events; counters are lower bounds until
  wraparound and cannot prove an operation's outcome.
* Both counters wrap modulo 2³², start at zero on device initialization
  including USB reset or reconnect, and are not cleared by channel reset.
  They are distinct from `counter_resets`, which must not wrap.
* Counting must not change transaction, abort or cleanup behavior, create
  bus activity, delay operations, or trigger retries. INFO remains a
  coherent snapshot; counters are not authorization or safety signals.

The treatment of the existing transaction, fault and discard counters
under supersession and stream reset remains open. See the separate
[draft counter vectors](../tests/conformance/ohbp-i2c-counters-draft.json);
they do not establish conformance to a released profile.

### I²C channel configuration

Write `clock_hz` as a [channel Feature write](#channel-feature-writes).
The device commits exactly the requested nominal clock or rejects the
write; it MUST NOT round. Besides the common reasons, it rejects zero, a
clock above 1000000 Hz (Fast-mode Plus, the fastest mode in this
profile), a clock the channel cannot produce and a clock that breaks the
[execution budget](#execution-budget).

**Supported rates.**

* General-purpose channels SHOULD accept 100000 and 400000 Hz;
  1000000 Hz is optional. Every rate in `std_clocks` MUST be accepted.
* Accept only rates the board and controller support within the
  applicable Standard-mode, Fast-mode or Fast-mode Plus electrical and
  timing limits. High-speed and Ultra Fast-mode are outside this profile.
* The clock is a nominal selection, not a measured frequency. Accepted
  rates describe the controller and adapter, not the attached bus. The
  system integrator and host are responsible for choosing a rate
  compatible with the complete active electrical bus, including
  unaddressed targets, pull-ups, capacitance and intervening multiplexers.

**Physical bus recovery is not guaranteed.** A target may hold SDA low
indefinitely. Neither a [channel reset](#channel-reset), a new USB
session, nor power cycling the adapter necessarily frees that line:
recovery may require resetting or removing power from the target or board.
OHBP 0.2 defines no I²C bus-clear command and MUST NOT use hidden clock
pulses during reset or discovery. Implementations report the bus as
unavailable when safe resume cannot be established. See the
[I²C bus-error and acquisition rules](openhidbus-device.md#bus-errors),
[safe-resume rules](openhidbus-device.md#safe-resume), and the
[I²C bus-clear design question](../docs/open-questions.md).

### I²C data report

Requests (Output) and responses (Input) use this layout and the
[shared data-report rules](#data-reports):

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `seq` | Transaction sequence; echoed in the response |
| 1 | 4 | `epoch` | Channel reset generation; echoed in the response |
| 5 | 1 | `cmd` | Request: `0x20` I2C_TRANSFER. Response: result status, `0x00` OK |
| 6 | 2 | `address` | [Target address](#target-address); echoed in the response |
| 8 | 2 | `write_count` | Request: payload bytes to write. Response: payload bytes written |
| 10 | 2 | `read_count` | Request: bytes to read. Response: bytes read |
| 12 | Variable | `data` | Request: exactly `write_count` payload bytes. Successful response: exactly `read_count` bytes; error response: empty |

**`write_count`** and **`read_count`** in a request give the number of
payload bytes in `data` and the length of the read phase; neither counts
the address. In a response they carry the [progress](#progress-counts).

**`data`** in a request holds exactly `write_count` payload bytes, written
on the bus in order after the address. In an OK response it holds exactly
`read_count` bytes received in bus order; in an error response it is
empty. The logical message ends after these bytes; frame padding is
separate and MUST be zero.

### I2C_TRANSFER `0x20`

One request describes one complete transaction to a single target. Below,
`w = write_count` is the number of payload bytes to write and
`r = read_count`.

#### Target address

`address` is a little-endian 16-bit field holding the target address
without the R/W bit:

| Bits | Meaning |
| ---: | --- |
| 0..9 | Address value |
| 10..14 | Reserved, zero |
| 15 | 1: ten-bit address, requires feature bit 0. 0: seven-bit address |

For example, seven-bit `0x50` is `50 00`, and ten-bit `0x2ab` is `ab 82`.

* A seven-bit address MUST be in `0x08..0x77`. Any other value with bit
  15 clear, including one above `0x7f`, returns INVALID: the field is well
  formed but the value is not allowed.
* A ten-bit address may be any value `0x000..0x3ff`.
* Nonzero reserved bits return MALFORMED.
* The address does not count toward `max_write`. Require
  `w <= max_write` and `r <= max_read`.

The host never encodes the R/W bit. The device builds every address phase
from `address` and sets R/W itself:

* Seven-bit address phases send `(address << 1) | direction`, write 0 and
  read 1.
* Ten-bit address-write sends `11110 A9 A8 0` then `A7..A0`.
* A standalone ten-bit read first sends that write address, then Sr. A
  ten-bit address-read after Sr sends only `11110 A9 A8 1`.

#### Operations

| `w` | `r` | Operation | Bus sequence (`S` START, `Sr` repeated START, `P` STOP) |
| ---: | ---: | --- | --- |
| >0 | 0 | Write | S, address-write, w bytes, P |
| 0 | >0 | Read | S, address-read, r bytes, P |
| >0 | >0 | Write-read | S, address-write, w bytes, Sr, address-read, r bytes, P |
| 0 | 0 | Address probe | S, address-write, P |

**Write-read** requires feature bit 1. If absent, return UNSUPPORTED;
never substitute two separate transactions.

**Address probe** requires feature bit 2, and ten-bit probes also require
bit 0; otherwise return UNSUPPORTED without bus activity.

* Succeed only if the target ACKs the complete write address and STOP
  succeeds.
* An address NACK returns ADDRESS_NACK with both progress counts zero
  after normal cleanup.
* The device never substitutes a dummy data byte. Even an address phase
  can have side effects, so hosts probe only as
  [building requests](openhidbus-host.md#building-requests) allows.

#### Completion

Report OK only after all required address phases are ACKed, all requested
write bytes are ACKed, all requested read bytes are received, the final
read byte is NACKed when applicable, and the controller completes STOP
without an unresolved controller error.

* Success returns `read_count = r` and exactly `r` bytes actually received
  in bus order (none for a write or probe). Never return stale bytes or
  pad a short read to success. See [Results](#results).
* OK does not mean a target has finished internal processing, such as an
  EEPROM write cycle. The host remains responsible for target-specific
  readiness and timing.

#### I²C request processing

After [request acceptance](#request-acceptance), a device continues in
this order and stops at the first row that applies. [Results](#results)
defines each status.

| Step | Condition | Result |
| ---: | --- | --- |
| 1..4 | [Request acceptance](#request-acceptance) | Discard, STALE_EPOCH or DUPLICATE |
| 5 | `cmd` is not `0x20` | UNKNOWN_COMMAND |
| 6 | Nonzero reserved `address` bits 10..14, or logical message length not exactly 12 plus `write_count` | MALFORMED |
| 7 | Seven-bit `address` outside `0x08..0x77`; see [target address](#target-address) | INVALID |
| 8 | Ten-bit address without feature bit 0, write-read without bit 1, or probe without bit 2 (and bit 0 for ten-bit) | UNSUPPORTED |
| 9 | `w > max_write` or `r > max_read` | LIMIT |
| 10 | Controller inhibited | CONTROLLER_INHIBITED |
| 11 | [Acquiring the bus](openhidbus-device.md#acquiring-the-bus) fails | BUS_BUSY, without START |
| 12 | Execute once, from START | The transfer result; unsafe cleanup returns INTERNAL and inhibits the channel |

Steps 1 to 10 generate no bus activity, and step 11 only observes the
lines. Execution begins at step 12.

The [wire examples](../docs/wire-examples.md#read-register-0x10-on-i²c-0-address-0x50)
show a complete encoded request and response.

### I²C payload sizing

#### I²C transaction limits

`max_write` and `max_read` are each at most `max_message_size - 12`; see
[message capacity](#message-capacity). Channels SHOULD advertise that
value unless the controller supports less.

| `max_message_size` | Largest `max_write` or `max_read` | Example |
| ---: | ---: | --- |
| 60 | 48 | Every message fits one frame |
| 1022 | 1010 | Write a 256-byte EEPROM page with a two-byte offset |

**Example.** That page write has `write_count` 258, so its request is
270 bytes: 12 header bytes plus 258 payload bytes. It takes five Output
frames, the last with 30 message bytes and 30 bytes of padding. The
12-byte response takes one Input frame. Reading the page back with a
write-read returns 268 bytes in five Input frames.

* Register or memory offsets sent in `data` count toward `max_write`; the
  `address` field does not.
* These are controller capacities, not target capabilities. Applications
  must respect the target's page boundaries and write-cycle timing.

#### Execution budget

Devices and hosts MUST reject an impossible execution budget. At the
current `clock_hz` and at every rate advertised in `std_clocks`, every
supported maximum transfer MUST satisfy:

```text
operation_ms * clock_hz >= 1000 * (9 * (w + r + address_bytes) + conditions)
```

* Use at least 64-bit arithmetic. Check `max_write` and `max_read`
  separately, and together when write-read is advertised.
* Evaluate ten-bit counts whenever feature bit 0 is advertised,
  otherwise seven-bit:
  * seven-bit: `address_bytes` is 1 per phase (`conditions` = 2 for
    write, read or probe; 3 for write-read);
  * ten-bit: `address_bytes` is 2 for write or probe (`conditions` = 2)
    and 3 for read or write-read (`conditions` = 3).
* A device MUST reject any clock write that breaks this inequality.
* This nominal check excludes clock stretching, clock tolerance,
  scheduling and cleanup, which MUST still fit within the measured
  [execution deadline](#deadlines).

**Worked examples.** A seven-bit write-read with `w=258`, `r=256`,
one address byte per phase and three condition allowances requires
`9 * (258 + 256 + 2) + 3 = 4647` clock periods. At 100 kHz,
`operation_ms=46` fails (`4,600,000 < 4,647,000`), while 47 ms passes
the nominal inequality (`4,700,000 >= 4,647,000`). For a ten-bit
standalone read of 32 bytes, `address_bytes=3` and `conditions=3`,
requiring 318 periods; 3 ms at 100 kHz fails and 4 ms passes. Passing
does not guarantee completion under stretching or other runtime
conditions.

**Choosing limits.** One `operation_ms` covers every clock and also bounds
[channel reset](#channel-reset), so a slow rate delays fault detection at
every rate. For example, a 1010-byte write plus 1010-byte read with
seven-bit addressing needs 18201 clock periods: about 46 ms at 400 kHz but
1821 ms at 10 kHz. Devices SHOULD advertise 10 kHz only when they need it,
and SHOULD then consider smaller `max_write` and `max_read` values.

## SPI channels

An SPI channel represents one controller and its chip selects. SPI
channel `i` uses Feature report `0x40 + 2i` for its
[INFO](#spi-info-capabilities), [clock ceiling](#spi-channel-configuration)
and [reset](#channel-reset), and data report `0x41 + 2i` for
[SPI_EXCHANGE](#spi_exchange-0x40), its only command.

### SPI INFO capabilities

Read Feature `0x40 + 2i` as described in
[Accessing Feature reports](#accessing-feature-reports).

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `features` | Optional capability bits |
| 1 | 1 | `controller_state` | As in I²C INFO |
| 2 | 2 | `max_exchange` | Largest exchange in bytes, positive, at most the [payload limit](#spi-payload-sizing) |
| 4 | 1 | `cs_count` | Number of chip selects, 1..8, as logical indices `0..cs_count-1` with a board-specific physical mapping |
| 5 | 1 | `cs_high` | Bit `n` set: select `n` is active-high, otherwise active-low; fixed by the board; bits at and above `cs_count` zero |
| 6 | 2 | `operation_ms` | Nonzero [execution deadline](#deadlines) of one exchange, in milliseconds |
| 8 | 2 | `max_message_size` | Maximum reassembled message length, excluding HID report ID and frame headers |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 4 | `reset_epoch` | Number of completed [channel resets](#channel-reset) in this USB session |
| 15 | 1 | `reserved` | Zero |
| 16 | 4 | `clock_hz` | Committed nominal SCK rate in Hz; [writable](#spi-channel-configuration) as a ceiling |
| 20 | 4 | `min_hz` | Lowest committable nominal SCK rate in Hz, defined below |
| 24 | 4 | `max_hz` | Highest committable nominal SCK rate in Hz, defined below |
| 28 | 12 | `reserved` | Zero |
| 40 | 12 | diagnostics | [Channel diagnostics](#channel-diagnostics) counters |
| 52 | 11 | `reserved` | Zero |

`controller_state`, `operation_ms`, `reset`, `reset_epoch`, `clock_hz`
and the diagnostics have the same offsets as in I²C INFO.
For `max_message_size` see [message capacity](#message-capacity).

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | LSB first |
| 1..3 | Reserved, zero |
| 4, 5, 6, 7 | SPI modes 0 (CPOL 0, CPHA 0), 1 (0, 1), 2 (1, 0) and 3 (1, 1) respectively |

At least one mode MUST be advertised. Mode 0 is not implied; MSB first is
always supported.

**Committable rates** are the nominal SCK rates the channel can produce
that satisfy its [execution budget](#spi-payload-sizing). **`min_hz`**
and **`max_hz`** are their inclusive bounds (`0 < min_hz <= clock_hz <=
max_hz`, within `u32`); intermediate rates need not all be committable.
`max_hz` reflects the adapter, not the target. Oscillator tolerance and
jitter may place measured SCK above `clock_hz`, so hosts and integrators
MUST account for documented tolerance against target limits.

**Validity.** SPI INFO that violates any constraint in this section,
its [payload sizing](#spi-payload-sizing), or the
[shared discovery rules](#discovery-rules-for-both-families) is invalid.

### SPI channel configuration

Write `clock_hz` as a ceiling in Hz, as a
[channel Feature write](#channel-feature-writes). The device commits the
highest committable rate not above the ceiling, which INFO then reports
in `clock_hz`; it MUST NOT exceed the ceiling, and a ceiling at or above
`max_hz` commits `max_hz`. Besides the common reasons, the device
rejects zero and any ceiling below `min_hz`. Every other ceiling has a
committable rate, so no further check applies.

See the [SPI speed example](../docs/wire-examples.md#selecting-an-spi-speed).

### SPI data report

Requests (Output) and responses (Input) use this layout and the
[shared data-report rules](#data-reports):

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `seq` | Transaction sequence; echoed in the response |
| 1 | 4 | `epoch` | Channel reset generation; echoed in the response |
| 5 | 1 | `cmd` | Request: `0x40` SPI_EXCHANGE. Response: result status, `0x00` OK |
| 6 | 1 | `flags` | Mode, bit order, expected select polarity and data directions; echoed |
| 7 | 1 | `cs` | Chip-select index; echoed |
| 8 | 2 | `count` | Request: bytes to clock. Response: bytes clocked |
| 10 | Variable | `data` | Request: the [payload](#spi-payload) set by TX. Successful response with RX: received bytes; otherwise empty |

**`flags`**:

| Bit | Meaning |
| ---: | --- |
| 0..1 | SPI mode, `2*CPOL + CPHA` |
| 2 | LSB first |
| 3 | Expected polarity of `cs`: 1 active-high, 0 active-low |
| 4 | TX: `data` carries the bytes to transmit |
| 5 | RX: the response carries the received bytes |
| 6..7 | Reserved, zero |

Bits 6..7 are reserved for later request options, each gated by an SPI
feature bit, such as select hold across requests or select timing. This
profile assigns none; see the [layout extension policy](#layout-extension-policy).

**`cs`** is a select index below `cs_count`.

**Directions.** Bits 4 and 5 choose which bytes travel over USB. Every
adapter MUST support all three valid combinations; there is no feature
bit. The wire is the same in each: the device clocks `8*n` cycles with
MOSI and MISO both active, so this is not 3-wire or half-duplex SPI.

| TX | RX | Exchange | Request `data` | OK response `data` |
| ---: | ---: | --- | --- | --- |
| 0 | 0 | Invalid | | |
| 1 | 0 | Write-only | `n` bytes to transmit | Empty; received bytes are discarded |
| 0 | 1 | Read-only | One fill byte, transmitted for each of the `n` bytes | `n` received bytes |
| 1 | 1 | Full duplex | `n` bytes to transmit | `n` received bytes |

**`count`** in a request is the number of bytes to clock, `n`. In a
response it carries the [progress](#progress-counts).

#### SPI payload

The request payload length depends only on TX (`flags` bit 4), never on
RX or `count`'s validity:

* **TX set:** exactly `count` bytes to transmit.
* **TX clear:** exactly one fill byte of any value `0x00..0xff`, also
  when RX is clear or `count` is zero. The device MUST NOT use any byte
  after the fill byte.

The response `data` holds exactly `count` received bytes in bus order,
one per clocked byte, in an OK response with RX set, whether read-only
or full duplex. It is empty in an OK response without RX and in every
error response, whatever the directions. The logical message ends after
these bytes; frame padding is separate and MUST be zero.

### SPI_EXCHANGE `0x40`

One request is one complete exchange: assert select `cs`, clock `8*n`
cycles full duplex, then deassert. Received byte `k` is the byte sampled
while transmit byte `k`, or the fill byte, was shifted out. The host
supplies any dummy bytes needed to clock out a target's response, so a
command, its dummy cycles and its data belong in one exchange. See the
[SPI wire example](../docs/wire-examples.md#exchange-two-bytes-on-spi-1-cs-1).

OK requires all `8*n` clock cycles, sampling of the requested receive
data and successful select deassertion without unresolved controller
error. SPI provides no target acknowledgement: OK does not establish
target presence, acceptance or command success.

#### SPI request processing

After [request acceptance](#request-acceptance), a device continues in
this order and stops at the first row that applies. [Results](#results)
defines each status.

| Step | Condition | Result |
| ---: | --- | --- |
| 1..4 | [Request acceptance](#request-acceptance) | Discard, STALE_EPOCH or DUPLICATE |
| 5 | `cmd` is not `0x40` | UNKNOWN_COMMAND |
| 6 | Logical message length inconsistent with the TX-dependent payload, or reserved `flags` bits set | MALFORMED |
| 7 | `count` zero, TX and RX both clear, or `cs` not below `cs_count` | INVALID |
| 8 | Mode not advertised, LSB first without feature bit 0, or `flags` bit 3 differs from the `cs_high` bit of `cs` | UNSUPPORTED |
| 9 | `count > max_exchange` | LIMIT |
| 10 | Controller inhibited | CONTROLLER_INHIBITED |
| 11 | Execute once | OK, or BUS_TIMEOUT or BUS_ERROR with progress; unsafe cleanup returns INTERNAL and inhibits the channel |

Steps 1 to 10 do not touch any pin.

### SPI payload sizing

`max_exchange` is at most `max_message_size - 10`; see
[message capacity](#message-capacity). Channels SHOULD advertise that
value unless the controller supports less.

| `max_message_size` | Largest `max_exchange` | Example |
| ---: | ---: | --- |
| 60 | 50 | Every message fits one frame |
| 1022 | 1012 | Exchange 500 bytes in one chip-select interval |

These are controller capacities, not guarantees about a target chip.

**Execution budget.** Devices and hosts MUST reject an impossible budget.
At the committed rate, the largest exchange MUST satisfy:

```text
operation_ms * clock_hz >= 8000 * max_exchange
```

* Use at least 64-bit arithmetic.
* `min_hz` MUST satisfy it, so every committable rate does.
* This nominal clocking minimum is necessary but not sufficient. Firmware
  MUST also allow for select setup and hold, inter-byte gaps, scheduling
  and safe cleanup within the [execution deadline](#deadlines).

For example, `max_exchange=500` requires a product of
`8000 * 500 = 4,000,000`. With `operation_ms=16`, 249999 Hz fails and
250000 Hz meets the inequality exactly. Because `min_hz` is committable,
firmware MUST advertise a higher value if select timing, gaps, scheduling
and cleanup do not also fit at that rate.

### SPI wire settings

**Mode.** Mode is `2*CPOL + CPHA` and MUST be advertised in `features`
bits 4..7. CPOL sets the
idle clock level; CPHA 0 samples on the leading edge, 1 on the trailing
edge. Consecutive exchanges may use different modes: before asserting
the select, the device MUST have SCK at the idle level of the request's
CPOL, and MUST NOT generate an SCK edge while any select is active
outside the `8*n` clock cycles of the exchange.

**Bit order.** `flags` bit 2 selects LSB first instead of MSB first within
each byte and requires feature bit 0.

**Chip select.** `flags` bit 3 MUST equal the advertised `cs_high` bit
for `cs`. It asserts the host's expected polarity and never changes
wiring or idle levels.

**Not in this profile:** select hold across requests (the select is
deasserted after every exchange, so a target command cannot span
requests), programmable select or inter-byte timing, 3-wire or
half-duplex wiring, dual or quad transfers and word sizes other than 8
bits; see [open questions](../docs/open-questions.md).

## Channel model

Rules shared by I²C and SPI channels: commands, versions, discovery,
diagnostics and configuration.

### Commands

Commands travel only in data reports; Feature reports carry no command.
Report IDs and command codes are separate namespaces. Each command's
layout is owned by its family section.

| Code | Command | Family |
| --- | --- | --- |
| `0x20` | [I2C_TRANSFER](#i2c_transfer-0x20) | I²C |
| `0x40` | [SPI_EXCHANGE](#spi_exchange-0x40) | SPI |

A family's command codes lie in the same 32-value range as its report-ID
block, so a trace shows the family in both. Every other code, including a
command of another family, is unassigned for that channel and returns
UNKNOWN_COMMAND. Code ranges are allocated in
[Extending OHBP](#extending-ohbp).

Future commands in a family MUST keep at least its minimum request
length (12 bytes for I²C, 10 for SPI) and
[pre-execution response layout](#data-reports), so an older minor
returns UNKNOWN_COMMAND rather than discarding a short header. Execution
errors retain [progress counts](#progress-counts).

### Protocol versions

This document defines **OHBP 0.2**, encoded as `protocol_major` `00` and
`protocol_minor` `02`. It is wire-incompatible with 0.1, which used
variable-size data reports and an interface-wide flush.

**Major 0 is the draft series.** Each `0.minor` is a separate profile.

* A device implements exactly the profile it advertises, and a host MUST
  accept only the exact `0.minor` values it implements.
* A frozen `0.minor` never changes; any later wire change needs a new
  version. `0.0` is not assigned, and hosts reject it.
* No major-0 implementation may claim released compatibility.

**Major 1 and later.** There is no version negotiation. The device reports
and implements exactly one version.

* A new minor only adds compatible functionality. A device MUST keep every
  earlier minor's layouts, limits and error meanings. Incompatible changes
  require a new major.
* The host uses its highest implemented minor that is no greater than the
  advertised one in the same major. It fails before opening a channel if
  there is none. The choice is local and is not sent to the device.
* Later majors MUST keep at least the 32-bit, non-wrapping, per-session
  epoch space defined here and MUST specify exhaustion and session
  transitions.

Identity and INFO layouts change within a major only as the
[layout extension policy](#layout-extension-policy) allows.

When a minimal interface match permits it, a host MUST read the permanent
Device Identity fields and reject an unsupported major before validating
all OHBP-specific report IDs or interpreting version-dependent fields.
This turns a future major into an explicit “unsupported version” result,
rather than an unexplained descriptor failure.

### Discovery rules for both families

* Capabilities, including `max_message_size`, are static for the configuration.
  The clock, `controller_state`, `reset_epoch` and
  [diagnostics](#channel-diagnostics) are live state. See
  [session transitions](#usb-reset-and-disconnect).
* All advertised combinations MUST work within the stated limits, subject
  to runtime errors. Never substitute another setting.
* INFO that violates a constraint on a shared field, such as a reserved
  `controller_state`, a nonzero `reset` or a zero `operation_ms`, is
  invalid. Hosts
  reject invalid INFO as [validating INFO](openhidbus-host.md#validating-info)
  describes.

### Channel diagnostics

Every I²C and SPI INFO report carries three read-only counters for its
channel. **They are always best effort.** They help a person investigate a
problem; no protocol decision or conformance result may depend on an event
having been counted, and they never replace a result, `controller_state`
or `reset_epoch`.

| Offset | Size | Field | Counts |
| ---: | ---: | --- | --- |
| 40 | 4 | `transactions` | Requests that reached the final, executing step of [I²C](#i²c-request-processing) or [SPI](#spi-request-processing) request processing, whatever the outcome |
| 44 | 4 | `faults` | Executed requests answered `0x12..0x15`; NACKs are excluded because probes and polling produce them normally |
| 48 | 4 | `discards` | Wrong-length Output reports for this channel, Output frames discarded during [reassembly](#reassembly), and complete messages discarded for a short header, `seq` 0 or a busy channel ([request acceptance](#request-acceptance) step 2) |

* `discards` can help diagnose framing or ordering faults, but cannot
  identify the cause of a particular timeout. It excludes frames with an
  unadvertised report ID, partial messages replaced by a valid START, and
  work dropped by a channel reset (including
  [request acceptance](#request-acceptance) step 1's reset cases) or
  session end.
* Each counter is a `u32` that wraps. All start at zero after device
  initialization, including USB reset and reconnect, and are never
  persisted or cleared. `reset_epoch` counts resets.
* A device SHOULD count each event but MAY miss any of them, under any
  conditions. It MUST NOT count an event twice or count one that did not
  happen, so a counter is a lower bound until it wraps. Hosts MUST NOT
  assume exact totals or an exact relationship between counters.
* Counting MUST NOT delay, alter or fail any other operation. Counters
  belong to the [consistent snapshot](#controller-state) and include every
  client's traffic.

### Layout extension policy

Within a major version, a later minor may extend the Device Identity
report and I²C and SPI INFO only as this table allows. In major 0 every
minor is a separate profile that hosts accept only exactly, so the last
column first binds hosts in major 1; until then the table constrains how
drafts evolve.

| Field | In 0.2 | A later minor MAY assign | Host seeing a newer compatible minor |
| --- | --- | --- | --- |
| I²C `features` bits 3..7; SPI `features` bits 1..3 | Zero | Optional capabilities that only make additional requests or field values valid | Ignore unknown bits; never use them |
| SPI `flags` bits 6..7 in requests | Zero; MALFORMED if set | Request options gated by a new SPI feature bit | Send only when advertised |
| I²C `std_clocks` bits 4..7 | Zero | Further guaranteed rates | Ignore unknown bits |
| I²C and SPI INFO offsets 8..9, `max_message_size` | Maximum reassembled message length in bytes, excluding report ID and frame headers | Keep the 0.2 family bounds (`13..1022` / `11..1022`) and units | Validate against those bounds |
| Reserved bytes: offset 15 and offsets 24..39 and 52..62 in I²C INFO; offset 15 and offsets 28..39 and 52..62 in SPI INFO | Zero | Optional read-only information, such as controller timing bounds (for example SPI select setup/hold and inter-byte gap bounds in offsets 28..39) | Ignore |
| Device Identity offsets 51..62 | Zero | Optional information that does not change shared framing or channel safety; never a new bus-family count | Ignore |
| `controller_state`, `reset`, I²C `topology`, SPI `cs_count` and unused `cs_high` bits | Defined values only | Never extended | Reject unknown values: they govern safe use |

* Devices MUST send zero in all bits and bytes unassigned in their
  advertised version.
* When `protocol_minor` equals a version the host implements, the host
  MUST reject any nonzero unassigned bit or byte. When `protocol_minor`
  is higher (in major 1 or later), the host MUST apply the last column
  of the table above.
* Extensions MUST NOT alter the meaning, limits or safe use of base
  fields, and clock or reset writes never touch reserved bytes. Changing
  the set of report IDs per channel, fixed-frame layout, shared endpoint
  recovery or interface selection, or adding a bus family, requires a new
  major version (or a new major-0 profile). Each added family or command
  needs its own wire assignment and conformance vectors.

### Channel Feature writes

A host writes a channel's Feature report to set its clock (`clock_hz`,
offset 16, 4 bytes) or reset it (`reset`, offset 10, 1 byte). Every
other data byte MUST be zero:

| `clock_hz` | `reset` | Every other data byte | Result |
| ---: | ---: | --- | --- |
| Nonzero | 0 | Zero | Validate and commit a clock write |
| 0 | 1 | Zero | Accept a channel reset |
| Any other combination | Any | Any | Stall; no state change |

* **Reset** is accepted in every state except [epoch exhaustion](#transaction-ids).
* **Clock writes** are rejected while the channel is inhibited,
  resetting or not Idle in the [state machine](#per-channel-state-machine)
  (after processing any recorded IN completion for the channel), and for
  family-specific reasons.

**Commit.** An accepted clock write commits atomically before the control
request completes, affects only this channel, and generates no bus
traffic, select edges or flash writes. Each transfer uses that clock
through STOP or abort. A request uses the clock committed when its END
frame is accepted. Subsequent INFO reads reflect the committed value until
another clock write or [session end](#usb-reset-and-disconnect); a
channel reset preserves it.

**Initial and nominal clock.** Firmware MUST select a supported clock at
startup and after USB reset or reconnect; there is **no protocol
default**. A channel reset MUST restore and verify the committed clock
before publishing state 0, or leave the channel
[inhibited](#controller-state). `clock_hz` is nominal: devices MUST NOT
claim exact frequency, product docs SHOULD state physical tolerance, and
hosts follow [host clock configuration](openhidbus-host.md#host-clock-configuration).

## Transactions and recovery

**At a glance (informative).**

![Request outcomes and recovery: a request can be discarded, rejected before execution, or executed; the host resets before reuse if completion is uncertain](../docs/diagrams/ohbp-request-recovery.svg)

The diagram summarizes the wire flow. The rules below define the meaning
of accepted, executed, delivered and uncertain. The host never replays an
operation with uncertain completion.

### Transaction IDs

`id` is five bytes: a nonzero **`seq`** at offset 0 and the little-endian
**`epoch`** at offsets 1..4. The device checks it during
[request acceptance](#request-acceptance).

* **Epoch.** `epoch` is the channel's `reset_epoch` as confirmed by the
  host; any other value returns STALE_EPOCH. Hosts confirm it with the
  [channel reset procedure](openhidbus-host.md#channel-reset-procedure)
  before their first request. Opening a channel deliberately costs one
  reset: only a reset makes a previous owner's reports stale.
* **Sequence.** The first request after a confirmed reset uses `seq` 1.
  A host retains that sequence while assembling or replacing an
  incomplete message; the `id` appears in the message's first frame.
  Except when recovery requires a reset, the host advances to the next
  sequence only after the complete request and its response have both
  been confirmed; 255 is followed by 1.
  A complete message with `seq` 0 is discarded.
* **Duplicate.** When the device arms the primary response to a request,
  that `id` becomes the channel's last completed ID, whatever the status.
  Reusing it for the next request returns DUPLICATE regardless of payload;
  the earlier result stands and is never replayed. STALE_EPOCH and
  DUPLICATE responses MUST NOT replace the last completed ID. A channel
  reset or device initialization clears it.

These checks catch host errors before any bus effect. They are not a
retry mechanism or general deduplication: only the last completed ID is
remembered. Hosts MUST NOT retransmit an uncertain request.

The host advances or recovers from an `id` as follows:

| Observed event | Host action |
| --- | --- |
| Valid response other than STALE_EPOCH, DUPLICATE or INTERNAL | Record it, then advance `seq` for the next request |
| BUS_BUSY response | No bus activity occurred; after recording the response, advance `seq` if retrying |
| STALE_EPOCH | Stop; confirm ownership and a new epoch through reset before reuse |
| DUPLICATE | The duplicate submission did not execute. A retained earlier result belongs only to its original logical request; never present it as the result of a different request, even with identical payload. If that earlier outcome is known and no completion remains uncertain, advance `seq` for a genuinely new request. Otherwise retain the earlier outcome as unknown and reset before reuse. Never replay automatically or reuse the ID |
| INTERNAL | Record the result as completion unknown; do not replay. Reset before another request, which uses the confirmed new epoch and `seq` 1 |
| Complete request discarded with no response | Completion is unknown; time out and reset before reuse |
| Output or response loss, timeout, or cancellation that leaves completion uncertain | Never advance for retransmission; reset before reuse |

**Limits.** An uncertain or superseded request requires a channel reset
before the next request; see
[unknown completion and recovery](openhidbus-host.md#unknown-completion-and-recovery).
The device cannot enforce this. When hosts follow it, a late report
carries an old `epoch` and matches nothing, and `seq` can wrap safely.
Epochs do not protect against:

* a report from an earlier USB session, because every session restarts at
  epoch 0. Hosts MUST use a [backend](#host-backends) that never delivers
  one;
* clients sharing a channel without coordination, which violates
  [single ownership](openhidbus-host.md#ownership-and-concurrency).

A future profile that widens `seq` or permits pipelining MUST define its
own wrap and collision rules and is an incompatible change.
At wrap, a host MUST have no outstanding request or unknown completion on
the channel before it reuses a sequence number. If it cannot establish
that invariant, it MUST reset the channel first.

**Epoch exhaustion.** `reset_epoch` never wraps. At `0xffffffff` the
device stalls further reset writes without any state change, but still
accepts requests with that epoch. Any handoff or recovery then requires a
new USB session, which restarts the epoch at 0.

### Request acceptance

The device applies these steps once to each complete message, using the
channel state when its END frame is accepted. It stops at the first row
that applies; otherwise it continues with the family's table
([I²C](#i²c-request-processing), [SPI](#spi-request-processing)).

| Step | Condition | Result |
| ---: | --- | --- |
| 1 | `seq` is zero, the channel is resetting, or reset invalidated this message | Discard: no response, no ID record |
| 2 | Another request is validating, executing or awaiting delivery of its response | Discard: no response, no ID record |
| 3 | [`epoch`](#transaction-ids) differs from the channel's `reset_epoch` | STALE_EPOCH; keep last completed ID |
| 4 | `id` equals the [last completed ID](#transaction-ids) | DUPLICATE; keep last completed ID |

A message that passes step 2 is **accepted for correlation**, even if step
3 or 4 rejects it, and gets one
[primary response](#per-channel-state-machine).
Correlation acceptance establishes that a response is required; it does
not establish controller availability. Command validation, inhibition
checking and bus acquisition remain pre-execution checks performed
afterward.

Response ownership is assigned once at END-frame acceptance:

* the channel owns exactly one primary response slot;
* STALE_EPOCH and DUPLICATE still own that slot until delivery or reset;
* pre-execution statuses also own the slot even though no bus operation ran;
* execution statuses and OK own the slot until final Input delivery;
* no later request may replace or queue a response for the same channel.

A host-read cancellation or reader handoff does not release this slot.
The device may continue holding a complete response; a host that loses
ownership of that response MUST reset the channel before submitting
another request. A stale response that later reaches a host is diagnostic
of the old session/epoch and does not change the current response slot.

**Back-to-back requests.** Processing recorded IN completions first (see
the [state machine](#per-channel-state-machine)) prevents discarding a
next request sent right after a complete response. One rare exception
remains: if the host's `ACK` of the final response packet is lost on the
wire, the next request can arrive before the USB retry finishes; step 2
then discards it, and the host recovers by timeout and
[channel reset](#channel-reset).

### Results

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire operation completed; exact success body required |
| `0x01 MALFORMED` | A complete message has reserved bits set or the wrong length |
| `0x02 STALE_EPOCH` | `epoch` of `id` is not the channel's current `reset_epoch` |
| `0x03 UNKNOWN_COMMAND` | Command not assigned for this channel's family |
| `0x04 UNSUPPORTED` | Capability, mode or address type not advertised, or `flags` select polarity differing from `cs_high` |
| `0x05 INVALID` | Invalid address or select, zero SPI count or no SPI direction |
| `0x06 LIMIT` | A count exceeds its advertised limit; see [oversized requests](#message-capacity) |
| `0x07 BUS_BUSY` | I²C bus unavailable before START; a retry may use a new request ID without resetting the device |
| `0x08 DUPLICATE` | Last completed request ID reused |
| `0x0a CONTROLLER_INHIBITED` | Valid command not started because safe controller operation has not been established |
| `0x10 ADDRESS_NACK` | I²C address phase rejected |
| `0x11 DATA_NACK` | I²C data byte rejected |
| `0x12 ARBITRATION_LOST` | Lost I²C bus ownership |
| `0x13 BUS_TIMEOUT` | Clock-stretch limit or abort cutoff reached, or aborted for [USB suspend](#usb-reset-and-disconnect) |
| `0x14 BUS_ERROR` | Other controller failure during execution |
| `0x15 INTERNAL` | Safe controller state was lost during execution or abort/cleanup; completion unknown and the channel is inhibited |

**Unassigned values.** Every status not in this table is a protocol
error, never success. The gaps `0x09` and `0x0b..0x0f` are kept
for later pre-execution conditions; no value is available for
implementation-specific use.

**Family-specific statuses.** SPI never returns BUS_BUSY, ADDRESS_NACK,
DATA_NACK or ARBITRATION_LOST; hosts treat them on SPI as protocol
errors.

Frames and messages discarded during [reassembly](#reassembly) or
[request acceptance](#request-acceptance) produce no status.
[`discards`](#channel-diagnostics) lists which of them may be counted.

**What each result means for execution.** A status describes only the
submitted request:

| Statuses | Submitted request | Counts and body |
| --- | --- | --- |
| `0x01..0x08`, `0x0a` | Rejected before execution; it generated no bus activity | Zero counts, empty body |
| `0x10..0x14` | Entered execution and stopped with a bus or controller error; cleanup was safe | [Progress counts](#progress-counts), empty body |
| `0x15 INTERNAL` | Execution or its abort/cleanup left the controller unsafe and completion unknown | Zero counts, empty body |
| `0x00 OK` | Completed entirely | Exact success body |

* **CONTROLLER_INHIBITED** says nothing about earlier operations or the
  physical bus. It changes no controller or bus state, clock, reset epoch,
  or diagnostic value. Normal request-correlation state, including the
  last completed ID, is still maintained as described in
  [request acceptance](#request-acceptance).
* **BUS_BUSY retry.** BUS_BUSY is returned before START and therefore
  establishes that this request generated no bus activity. After receiving
  its response, a host MAY retry the same operation without resetting the
  channel, but MUST use the next `seq` value for the confirmed epoch. It
  MUST NOT retransmit the completed request ID. This permission does not
  apply to execution errors, whose bus effects may be partial.
* **INTERNAL** is sent only after inhibition is published, as in
  [controller state](#controller-state), and means completion unknown
  after the operation reached execution. Deterministic pre-execution
  checks never return it. An implementation fault before execution that
  prevents a protocol result is an internal device failure, not an OHBP
  execution status; the device MUST inhibit the channel and prevent
  further use until initialization or reset can re-establish safe state.
* Even zero progress counts do not prove the absence of side effects.

#### Progress counts

Errors `0x10..0x14` carry progress with empty `data`: `write_count` and
`read_count` on I²C, and `count` (complete clocked bytes regardless of
direction bits) on SPI. Every other error reports zero counts.

For an OK response, the counts MUST be:

| Successful operation | Required counts |
| --- | --- |
| I²C transfer | `write_count = w`, `read_count = r` |
| I²C address probe | Both counts zero |
| SPI exchange | `count = n` |

* Count only ACKed I²C payload writes, complete received I²C payload
  bytes (including a final NACKed byte), and complete clocked SPI bytes.
  A STOP failure with safe cleanup keeps confirmed counts with empty
  `data`.
* **Bounds.** Known counts MUST satisfy `write_count <= w`,
  `read_count <= r` and `count <= n`. Unused I²C directions MUST be
  zero (`w == 0` implies `write_count == 0`; `r == 0` implies
  `read_count == 0`).
* **Combined I²C (`w > 0, r > 0`).** `read_count` MUST be zero whenever
  `write_count != w` (including `0xffff`). Entry into the read phase or
  a nonzero `read_count` establishes `write_count == w`.
* **`DATA_NACK`** requires `w > 0`, `read_count == 0`, and
  `write_count < w` unless `write_count == 0xffff`.
* **`0xffff` (unknown).** Used only in `0x10..0x14` for an active
  direction whose count cannot be established; never replace a known
  count or pair `0xffff` with read data.
* **`ADDRESS_NACK`.** Address phases are not counted in `write_count`.
  Every `ADDRESS_NACK` reports
  `read_count == 0`, with `write_count == 0` on the first address phase
  and `write_count == w` on the read address after Sr.
* **`ARBITRATION_LOST`.** Release the bus without generating STOP.
  Report the confirmed counts at the point of loss, including any
  ACKed writes or complete reads before loss. Use `0xffff` only for an
  active direction whose progress cannot be established; the bounds
  and combined-transfer phase rules above still apply.

### Per-channel state machine

Each channel runs this state machine independently. Feature reports do
not change it, except a channel reset.

**Primary response rule.** Unless superseded by a channel reset or
session end, each request [accepted for correlation](#request-acceptance)
gets one result and at most one primary response; discarded requests get
none. Transport failure MUST NOT cause re-execution or response replay
(USB hardware packet retries are not replay).

Once any response frame becomes eligible for transmission, the status,
counts and body of that logical response MUST remain immutable until the
response is delivered, invalidated by an IN clear, or superseded by a
channel reset or session end.

| State | Event | Required action and next state |
| --- | --- | --- |
| Any | Complete request message discarded by [request acceptance](#request-acceptance) | No response, ID record or state change |
| Idle | Complete request message accepted for correlation | Validate |
| Validate | Request | Apply the family's request-processing table; Respond on error; otherwise Execute |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
| Respond | Device USB controller reports successful completion of the final response frame (host ACK) | Release primary response state and return to Idle |
| Respond | [IN endpoint cleared](#endpoint-halt) | Invalidate an undelivered response and return to Idle |
| Any | [Channel reset](#channel-reset) accepted | Publish state 2, discard queued Output frames and partial messages; enter Resetting |
| Resetting | Reset procedure finished | Publish the new `reset_epoch` and state 0 or 1; Idle with no response |
| Any | USB reset, configuration change, non-stalled `SET_INTERFACE`, or detach with VBUS loss sensed | Abort, invalidate pending work and reports, and initialize; see [USB reset and disconnect](#usb-reset-and-disconnect) |
| Any | Power loss | All state lost; initialize at power-up |

* Before testing whether a channel is still in Respond (for
  [request acceptance](#request-acceptance) step 2 or a
  [clock write](#channel-feature-writes)), the device MUST process any
  IN completion the USB controller has already recorded for that channel.
* Never withhold or stall the shared OUT endpoint because one channel is
  busy, and never queue, replace or run parallel commands on one channel.
* Hold a pending response until its final frame completes on USB, an IN
  clear invalidates it, or a reset supersedes it; do not drop it on an
  execution timeout.
* Sibling channels MUST remain serviceable.

### Controller state

`controller_state` in [I²C INFO](#i²c-info-capabilities) and
[SPI INFO](#spi-info-capabilities) is 0 operational, 1 inhibited or 2
resetting; other values are reserved. It is local to one channel and
reports neither bus idle nor target health. Inhibition and recovery on
one channel MUST NOT change a sibling's state.

An operational I²C controller (`controller_state` 0) does not mean the
physical bus is available. A target or other master may hold the bus,
causing `BUS_BUSY` during acquisition without inhibiting the controller.
Conversely, `controller_state` 1 means safe controller operation has not
been established, so the request is rejected as `CONTROLLER_INHIBITED`
before bus acquisition.

**Inhibition.** Each family defines when its controller is safe to
resume; see [safe resume](openhidbus-device.md#safe-resume). If those
conditions cannot be established:

* return INTERNAL for the operation that encountered the failure and
  inhibit further transfers;
* later requests return CONTROLLER_INHIBITED after normal request
  validation, and the submitted operation does not start;
* clock writes are rejected.

Only a [channel reset](#channel-reset) or device initialization (power-up,
USB reset or reconnect) re-evaluates inhibition: each re-checks the
safe-resume conditions and publishes 0 only if they hold, otherwise 1.
A device MUST NOT clear inhibition at any other time, even when a later
internal check succeeds, so that every return from 1 to 0 is visible to
the host as a changed `reset_epoch` or a new enumeration. Recheck bus
availability separately; clearance does not undo prior effects.

**Publishing state.**

* At startup and after reset or reconnect, publish 0 only once
  initialization and the safe-resume conditions succeed.
* Publish 2 from acceptance of a [channel reset](#channel-reset) until it
  completes, then 0 or 1 together with the new `reset_epoch`.
* A channel that fails initialization MAY still enumerate with state 1 if
  it can provide valid INFO, including its committed clock, and enforce
  inhibition. Do not expose fabricated discovery data.
* Controller re-initialization during a [channel reset](#channel-reset)
  (step 6) restores the clock as described in
  [initial clock](#channel-feature-writes). Any other re-initialization,
  for example within abort cleanup, MUST NOT change the clock,
  `controller_state` or `reset_epoch`.

**Consistent snapshots.**

* Each GET_REPORT MUST sample the clock fields, state, `reset_epoch`
  and the [diagnostic counters](#channel-diagnostics)
  together at one instant during the read. A read
  overlapping a transition may reflect either side, never values that did
  not coexist.
* Publish inhibition before returning the failure that caused it. Reads
  begun afterwards MUST show 1 until a channel reset or device
  initialization re-evaluates it.
* Static fields do not change during these transitions.

### Channel reset

A channel reset returns one channel to Idle with no work, no pending
response and no ID history. It is the only recovery tool for a channel;
hosts follow the
[channel reset procedure](openhidbus-host.md#channel-reset-procedure).

It recovers the adapter, not the bus. It does not reset a target, free a
target-held SDA line, prove that the bus is idle, or undo or reveal the
effects of an aborted transfer. An aborted transfer has unknown
completion; never replay it automatically.

**Request.** Write `reset` 1 as a
[channel Feature write](#channel-feature-writes); see the
[reset example](../docs/wire-examples.md#read-register-0x10-on-i²c-0-address-0x50).
The device accepts it in every channel state except on
[epoch exhaustion](#transaction-ids). It MUST complete the control request
promptly, without waiting for the work below. Completion means only that
the reset was accepted.

**On acceptance**, the device:

1. publishes `controller_state` 2 (resetting);
2. invalidates all pending work, partial messages and buffered Output for
   this channel.

**Then, asynchronously**, it:

3. aborts any executing request as at the [abort cutoff](#deadlines). On
   I²C, attempt STOP if still in control, never after arbitration loss; on
   SPI, apply the [SPI abort sequence](openhidbus-device.md#spi-abort-sequence);
4. discards any undelivered response. If a frame has already started, it
   may finish without sending any later frame. A late completion MUST NOT
   affect a newer response;
5. clears the transaction-ID history;
6. reinitializes the controller with every SPI select inactive, and
   restores and verifies the committed clock;
7. in one atomic update, increments `reset_epoch` and publishes
   `controller_state` 0 if the safe-resume conditions hold, otherwise 1.
   The channel is then Idle.

**Output fence.** The device MUST NOT process any Output frame for this
channel that it received before step 7, including one that software has
not yet seen. Callback order alone does not guarantee this. Without the
fence, an old request could occupy the channel with a STALE_EPOCH
response. Any bounded mechanism is allowed, such as tagging frames by
generation or draining the endpoint. A START frame received after step 7
is processed normally.

**Timing.** Step 7 completes within `operation_ms` of the accepted reset
write, regardless of USB delivery; a device MUST size `operation_ms`
accordingly. A reset whose cleanup fails still completes, leaving the
channel inhibited. Time in [suspend](#usb-reset-and-disconnect) is
excluded. See
[channel reset execution](openhidbus-device.md#channel-reset-execution).

**Overlapping resets.** A reset accepted during a reset joins it: the
deadline is not extended and `reset_epoch` increments once.

**Isolation.** A reset MUST NOT generate bus traffic beyond step 3 or
change another channel's bus or controller state.

**Host side.** A reset does not cancel Output queued in the host or drain
its Input. Before submitting a reset, the host MUST stop new Output for
that channel and ensure that earlier Output can no longer reach the
adapter. If it cannot establish this, it MUST keep the channel out of
use. Before reuse, drop any partial response and reject complete old
responses by their stale `epoch`.

`reset_epoch` is 0 after device initialization, including USB reset or
reconnect. It is only compared for equality.

### Independent channels

* Channels MUST keep separate request, response and controller state, ID
  history and deadlines.
* A device MUST allow independent controllers to execute at the same time.
  Sending or receiving frames MUST NOT serialize bus execution, pause a
  reset or extend a sibling's deadline.
* Expose one channel per physical bus, never aliases for the same wires.
  For mutually exclusive pin mappings, expose only the active one until
  re-enumeration.
* Targets or chip selects on one controller share its channel and are
  serialized.
* OHBP promises no synchronized starts, cross-channel ordering or
  atomicity.

**Shared delivery.** All responses leave through one interrupt IN
endpoint. A response frame is **eligible** when the response contents are
final, its preceding frame has completed, and no reset, suspend or
endpoint recovery blocks it. The device MUST schedule eligible frames
fairly, for example round-robin: while a channel has an eligible frame,
no other single channel may send more than one frame before it. Long
messages get no priority, and a blocked channel MUST NOT delay others. If
the host stops reading, delivery stalls for every channel, so hosts
[keep reading](openhidbus-host.md#ownership-and-concurrency).

**Throughput (informative).** An interrupt endpoint carries at most one
64-byte frame per polling interval, which sets these ceilings in each
direction:

| Polling interval | Nominal 64-byte frame opportunities per second | Nominal polling budget for a 1012-byte full-duplex SPI exchange |
| --- | ---: | ---: |
| 1 ms (full speed) | 1,000 | 36 ms (18 request + 18 response frames) |
| 125 µs (high speed) | 8,000 | 4.5 ms |

All channels share these ceilings. These budgets exclude SPI execution,
host scheduling, competing channels, polling alignment, USB retries and
suspend, and OHBP guarantees no delivery time. To reduce latency, hosts
keep a read pending at all times and submit work to idle channels without
waiting for other channels' responses.

### Deadlines

`operation_ms` bounds execution from acceptance of the request's END frame
until the result is ready, including validation, I²C acquisition, abort
and cleanup. USB delivery and host latency are excluded.

* **Abort cutoff.** The device MUST choose a cutoff early enough to abort,
  clean up and prepare a result within `operation_ms`. A transfer still
  running at the cutoff is aborted: return BUS_TIMEOUT if cleanup is safe,
  otherwise INTERNAL. The cutoff is internal and may vary by operation.
* **Acquisition.** If I²C acquisition cannot complete before the cutoff,
  return BUS_BUSY. Preserve an earlier bus failure as the
  [bus rules](openhidbus-device.md#bus-errors) specify.
* **One bound per channel.** `operation_ms` does not change with the clock
  or the request, and also bounds [channel reset](#channel-reset). It must
  therefore fit the slowest advertised rate; see
  [choosing limits](#execution-budget). It does not promise tolerance of
  any particular clock stretch.
* **Host timeouts.** A host timeout or cancellation does not stop or roll
  back an operation, and never permits reuse of its `id`; see
  [host waits](openhidbus-host.md#host-waits).

**Feature write ordering.** The device MUST process Feature requests in
control-request order and MUST NOT defer an accepted clock write. That
does not show that an earlier host write has left the host's queue. Before
relying on a later Feature request, including a reset, the host MUST
establish that each earlier write completed or can no longer take effect;
see [Feature write ordering](openhidbus-host.md#feature-write-ordering).
If it cannot, it MUST keep the channel out of use; a reset is not a
remedy. A control timeout does not prove rejection. A later INFO read
confirms the clock, and `controller_state` with `reset_epoch` confirms a
reset.

### USB reset and disconnect

Session end affects all OHBP channels. Reinitialization resets epochs
and diagnostics to zero, selects supported clocks and rechecks controller
safety. Hosts MUST rediscover live state and establish channel ownership
before reuse. Preserving counters means not clearing them; normal updates
can still occur.

| Event | Session and live state | Pending work | Static capabilities |
| --- | --- | --- | --- |
| [Channel reset](#channel-reset) | Same session; affected epoch advances once, clock and counters preserved | Invalidate on that channel | Preserve |
| USB reset or accepted `SET_CONFIGURATION` (including 0 or current value) | End; reinitialize | Abort and invalidate | Rediscover when configured |
| Accepted `SET_INTERFACE` | End; reinitialize OHBP only | Abort and invalidate | Preserve |
| Confirmed `SET_INTERFACE` stall | No change | Unaffected | Preserve |
| Suspend/resume | Same session; no reinitialization | Finish or abort as below | Preserve |
| Detach or power loss | End; reinitialize on detection or reconnection as below | Unconfirmed outcomes unknown | Rediscover |

**USB reset or configuration change.** Immediately upon observing the
event (without waiting for enumeration), the device aborts active work
safely as in a [channel reset](#channel-reset), releases bus lines and
deasserts selects, invalidates all pending requests, responses, ID
history and late driver completions, and reinitializes every channel as
at power-up (publishing `controller_state` 1 if cleanup cannot establish
safe resume). `max_message_size` is static configuration data; hosts
MUST still rediscover and validate every channel after re-enumeration.
After an observed or suspected session end, the host MUST stop submitting
work until it has drained and discarded every queued Input report and
re-established a report boundary. Epoch zero is not sufficient to
distinguish a stale response from a response in the new session. Before
the first request in a new session, the host MUST also drop any queued
Input report for that channel; an already queued report cannot belong to
a request not yet sent in the new session.

**Interface change.** The OHBP interface uses only alternate setting 0.
The device MUST either stall `SET_INTERFACE` or handle it as an
OHBP-scoped configuration change. On an uncertain outcome (including a
timeout), the host MUST stop using the interface, treat unresolved work
as unknown, and establish a new USB session before reuse.

**Power loss and detach.** While unpowered, an active transfer stops
immediately without STOP or controlled select deassertion; product docs
SHOULD state unpowered and power-up pin behaviour. A powered device that
senses VBUS loss MUST treat it as a USB reset; otherwise it follows the
suspend rules below, and the USB reset at reconnection clears held
state.

**Suspend.** Suspend does not break report framing:

* Finish active work within `operation_ms` if the suspend power budget
  allows; otherwise abort it before reducing power as at the
  [abort cutoff](#deadlines) (returning BUS_TIMEOUT, BUS_BUSY or
  INTERNAL; bus-powered devices typically need this within USB 2.0
  §7.1.7.6's 10 ms limit).
* An active reset MUST finish its bus abort and safe cleanup before
  power is reduced; controller reinitialization may finish after resume
  before publishing state 0/1 and advancing `reset_epoch`. Suspended
  time is excluded from `operation_ms`.
* Hold any ready response until resume (or discard it on USB reset).
  Remote wakeup is outside 0.2; implementations MUST NOT claim a bounded
  end-to-end latency across suspend.
* A device that loses OHBP state during suspend MUST make the host observe
  a USB reset or disconnect before accepting requests.

## USB HID binding

### Interface and endpoints

* Every adapter MUST expose exactly one OHBP HID interface with one
  top-level Application collection, Usage Page `0xFF4F`, usage `0x4842`.
  The values are vendor-defined and unregistered; a matching usage alone
  never identifies OHBP. See
  [identifying an OHBP interface](openhidbus-host.md#identifying-an-ohbp-interface).
* The interface has one interrupt IN and one interrupt OUT endpoint,
  shared by all channels. Feature reports use the default control
  endpoint.
* **Speed and packets.** OHBP requires full- or high-speed operation. Both
  interrupt endpoints MUST have `wMaxPacketSize` 64 at either speed.
  Devices SHOULD request the shortest polling interval they can service:
  * full speed: `bInterval` 1 (1 ms);
  * high speed, where the period is `2^(bInterval-1)` microframes:
    `bInterval` 1 to 4 (125 µs to 1 ms).
* No transfer body contains a channel number. USB interface numbers,
  paths, VID/PID and strings are transport metadata, not channel numbers.

### Report framing

Both endpoints have `wMaxPacketSize` 64, so each 64-byte data report fits
one interrupt packet. No zero-length packet is used. A report of any other
length is invalid and MUST be discarded. A report boundary ends one frame,
not one message; [START and END](#frame-and-message-sizes) delimit
messages.

#### Output frames

The device checks the report ID and length, then applies the
[reassembly](#reassembly) rules. Discarded frames cause no response or bus
activity.

The host MUST preserve frame order within each channel. It MAY have frames
for different channels outstanding at once only if the backend guarantees
that order and whole 64-byte reports; otherwise it MUST serialize Output
on the interface.

**Uncertain Output.** If the backend does not confirm that a frame was
sent, the device may already have the whole request. The host MUST:

1. treat that request's completion as unknown;
2. stop sending on that channel and ensure that earlier writes can no
   longer reach the device;
3. complete a [channel reset](#channel-reset) before reuse.

Other channels stay usable. If the affected channel cannot be identified,
stop all Output and recover every channel whose completion is uncertain.

**Abandoning a message.** A host may replace a partly sent request by
sending a new START with the same `seq`, but only if END was not sent,
every frame sent was confirmed and no other frame of it is queued.
Otherwise it MUST reset the channel before reuse.

#### Input transfers

**Device delivery.** The device sends a response's frames in order, each
after the previous transfer completes. The response is **delivered** when
the device's USB controller reports successful completion of the END frame,
meaning it saw the host's ACK. This does not show that the host application
received or validated it.

The device does not replay a logical response. Successful device delivery
does not guarantee that the host application receives or validates the
complete response; a lost response leaves the outcome unknown.

**Host recovery.** If an Input failure, invalid frame, invalid response,
cancelled read, lost report or local timeout leaves a request's result
uncertain, the host MUST:

1. treat its completion as unknown and never replay it;
2. drop any partial response;
3. complete a [channel reset](#channel-reset) before reusing the channel.

If the affected channel cannot be identified, recover every channel with
an outstanding request.

**Changing readers.** Cancelling a host read does not tell the device
anything, and the OS may keep polling. After cancellation, reader loss or
an ownership change, the host MUST resume at a known 64-byte report
boundary before it submits work or accepts results, and ignore
continuation frames until a START. If the backend cannot provide that
boundary, the host MUST NOT use the interface. It may resolve this after
an explicit, confirmed new USB session or backend reader reset.
A complete stale response is discarded and does not invalidate a current
request.

#### Endpoint halt

A device MUST NOT halt an interrupt endpoint because of report content,
length or framing. A halt is for an unrecoverable endpoint, DMA or
packet-loss fault, not an I²C or SPI status.

`CLEAR_FEATURE(ENDPOINT_HALT)` is transport recovery only. It changes no
channel epoch or controller state and creates no bus activity.

* A successful OUT clear drops incomplete Output frames and incomplete
  logical messages on all channels.
* On a successful IN clear, first process any final-frame completions
  already recorded by the USB controller. Invalidate every remaining
  undelivered response. The USB controller MUST discard or withdraw any
  frame started before the clear before resuming IN delivery at the
  cleared endpoint's data-toggle state; send no later frame of that
  response. A late completion MUST NOT affect a newer response.
* A successful OUT clear drops incomplete Output frames and incomplete
  logical messages on all channels. A host that cannot identify the
  affected channel recovers every channel with outstanding work.
* If a host-initiated clear is uncertain, the host MAY retry that same
  clear once with a finite control-transfer deadline. If it is still
  uncertain or cannot confirm the endpoint state, stop using the
  interface and require a confirmed new USB session before reuse.
  Never infer success from a timeout or replay an uncertain operation.


#### Host backends

A host MUST use a backend shown to meet these requirements, and MUST
reject the interface if it cannot preserve whole 64-byte reports or
per-channel frame order. Buffer capacity or successful submission alone
proves neither, and evidence for one operating system or backend version
does not cover another.

| Event | Required backend behaviour |
| --- | --- |
| Output | Send exactly one 64-byte report per frame, in order within each channel |
| Failed or cancelled Output | Report failure unless the frame is confirmed sent |
| Input | Return each 64-byte report whole, separately and once |
| Cancelled read or new reader | Preserve or re-establish the [report boundary](#input-transfers) |
| IN halt | Report the failure, or let the host detect it by timeout |
| Endpoint clear | Report a failed or uncertain explicit clear; it need not expose an automatic clear as a separate event |
| New USB session | Establish a new report boundary and never deliver ambiguous old-session Input to new work |

### Report descriptor

The descriptor MUST declare Feature report `0x01` and, for each advertised
channel, exactly the reports in the
[allocation](#report-id-allocation).

* Every report uses Report Size 8 and Report Count 63 (`0x3f`), which
  excludes the report ID.
* Output data reports use interrupt OUT and Input data reports use
  interrupt IN. The device MUST stall every `GET_REPORT` or `SET_REPORT`
  whose report type is not Feature (`0x03`).
* Stalling `GET_REPORT(Input)` deliberately departs from HID 1.11 §7.2.1,
  which expects an answer. A second read path could consume or duplicate a
  response. The rule is mandatory in 0.2 and is covered by the
  [freeze gate](#transport-qualification).
* Other HID class requests, such as `SET_IDLE`, `GET_IDLE` and
  `SET_PROTOCOL`, MAY be stalled and MUST NOT change any OHBP state.
  Hosts MUST NOT depend on them.

A report ID is a HID global item, so it applies to every following main
item until changed. This template declares an adapter with one I²C and
one SPI channel (hex):

```text
06 4f ff 0a 42 48 a1 01     Usage Page 0xFF4F, usage 0x4842, Application
15 00 26 ff 00 75 08        bytes 0..255, 8-bit fields
85 01 09 04 95 3f b1 02     report 0x01: Device Identity Feature
85 20 09 05 95 3f b1 02     report 0x20: I²C 0 INFO Feature
85 21 09 02 95 3f 91 02     report 0x21: I²C 0 request Output
      09 03 95 3f 81 02     report 0x21: I²C 0 response Input
85 40 09 06 95 3f b1 02     report 0x40: SPI 0 INFO Feature
85 41 09 02 95 3f 91 02     report 0x41: SPI 0 request Output
      09 03 95 3f 81 02     report 0x41: SPI 0 response Input
c0                          end collection
```

The Input item reuses the preceding report ID, so each data ID is declared
once per direction. For each further channel, repeat its family's three
report items with the next [report IDs](#report-id-allocation); I²C 1, for
example, uses `85 22` and `85 23`. `max_message_size` appears only in INFO
and never changes the descriptor.

| Usage | Meaning |
| --- | --- |
| `0x4842` | OHBP interface (Application collection) |
| `0x02` | Request |
| `0x03` | Response |
| `0x04` | Device Identity |
| `0x05` | I²C INFO |
| `0x06` | SPI INFO |

The report ID, not the usage, identifies the channel.

### Discovery checks

Before its first clock write, channel reset or data frame, the host MUST
validate the descriptor and each channel's INFO. When enough of the
interface is identifiable to permit a Feature read, version checks come
first as [protocol versions](#protocol-versions) requires; an unsupported
major is not reported as a descriptor conflict.

| Problem | Examples | Effect |
| --- | --- | --- |
| Unsupported version | Permanent Device Identity fields advertise a major the host does not implement | Reject without interpreting version-dependent fields |
| Descriptor conflict | Missing or ambiguous evidence; Report Count other than 63; Report Size other than 8; mismatched or unpaired data reports; wrong usage; constant padding fields | Reject the whole interface |
| INFO conflict | A value outside the [message capacity](#message-capacity) bounds, or any other invalid INFO | Reject that channel |
| Host limit | The host cannot handle the channel's `max_message_size` | Reject that channel locally; never truncate messages |

One valid channel does not imply that the others are usable.

## Security considerations

OHBP gives a host direct control of physical buses. It provides no
authentication, authorization, encryption or integrity protection beyond
USB itself.

* **Access control.** Any process that the operating system lets open the
  OHBP interface can reset any channel and drive any target on it.
  Restricting access, for example by device-node permissions, is the
  host platform's responsibility; the protocol cannot distinguish users.
* **Device identity is unauthenticated.** The usage values,
  `signature`, `device_uid` and strings can be spoofed by any USB
  device. Hosts follow [trust](openhidbus-host.md#trust) and select
  adapters explicitly.
* **Reports are untrusted input in both directions.** A device bounds
  every copy by the advertised limits and touches no peripheral before
  request processing reaches execution. A host validates every Feature
  and Input report, including sizes and counts before allocation, as in
  [validating a response](openhidbus-host.md#validating-a-response).
* **Bus side effects.** Writes, address probes, SPI exchanges and aborts
  can change target state, even through a bare address phase; see
  [building requests](openhidbus-host.md#building-requests).
* **No other side effects.** OHBP defines no firmware update, persistent
  configuration or flash write. A device MUST NOT let an OHBP report
  trigger anything outside the channel operations defined here.
* **Privacy.** `device_uid` and the USB serial string are persistent
  identifiers that can track a user across hosts. Products for which that
  matters MAY report `device_uid` as all zero. Hosts SHOULD NOT log or
  transmit identifiers or bus payloads by default. The
  [diagnostic counters](#channel-diagnostics) provide best-effort
  aggregate traffic and outcome information, not exact usage, and never
  reveal payload. Applications needing isolation must own the adapter
  exclusively.
* **Denial of service.** One owner can hold a channel indefinitely; a
  host that stops reading Input reports stalls delivery on every channel
  ([delivery is shared](#independent-channels)); tight Feature polling
  can crowd the control endpoint ([host waits](openhidbus-host.md#host-waits)).
  A process that ends partway through a message leaves only one bounded
  [partial message](#reassembly), with no bus effect.
  Bus execution and channel resets still meet their deadlines, and the
  effect is confined to that adapter.

## Conformance coverage

Every normative rule MUST have at least one conformance vector before a
minor is frozen. Vector naming and the report-visible groups are defined
in [OHBP conformance coverage](openhidbus-conformance.md); host and
device groups are in their references. Vectors run against fakes;
hardware runs are separate evidence and never substitute for them.

### Transport qualification

These scenarios define the evidence required for a compatibility claim;
they do not assert that any platform has passed. Test Windows HIDClass,
Linux hidraw and macOS IOHIDManager separately for each backend claiming
support.

| Result | Meaning |
| --- | --- |
| Pass | A concrete fixture and trace demonstrate that the applicable scenario and all required observations match |
| Fail | A concrete applicable scenario was attempted and did not match |
| Unverified | The scenario applies, but required evidence was not captured or was ambiguous |
| Not Applicable | The product and that scenario have no observable behavior in common; the exclusion requires a reason |

Neither Unverified nor Not Applicable proves the behavior of an applicable
scenario. A fixture-only test covers a product only when the fixture
preserves the required USB, channel and bus behavior for that claim.


**Record.** A claim MUST be backed by a retained record of the test date,
OS, backend, firmware and USB-stack versions, descriptor, USB speed,
polling interval, per-scenario results and the trace used to tell USB
delivery from bus execution.

Inspection of the [best-effort diagnostic counters](#channel-diagnostics)
is optional supporting evidence. Counter values MUST NOT determine Pass
or Fail for framing, execution, delivery or recovery.

| Priority | Scenario | Applies to | Expected observation |
| --- | --- | --- | --- |
| High | Frame boundaries | All | Back-to-back frames, in both directions, arrive whole, once and unchanged. With several channels, mix their report IDs. |
| High | Message sizes | All | The shortest and largest messages the channel supports reassemble correctly, as does an exactly 60-byte message where supported. Each request executes once. |
| High | Interleaving | Multi-channel, multi-frame | Frames of two channels interleave in both directions. Each channel reassembles independently and delivery stays fair. |
| High | Invalid frames | All | Bad flags, `valid_length`, index or padding, an oversized message, a non-END frame reaching `max_message_size`, and a missing END cause no bus activity and no response. |
| High | Wrong message length | All | An early END returns MALFORMED if the fixed header is complete, otherwise nothing. Neither causes bus activity. |
| High | Uncertain Output | All | Interrupt a write at each frame and lose confirmation of the last. The host resets only that channel and never replays. |
| High | Control-read stall | All | `GET_REPORT(Input)` stalls when idle and with a response pending. Enumeration succeeds and the response still arrives once over interrupt IN. |
| High | USB session boundary | All | Reset or reconfigure the USB interface with queued Input reports from the old session. Verify the host discards old reports, does not submit work while the queue is ambiguous, and accepts work only after a known report boundary and rediscovery. |
| Medium | START replaces partial message | Multi-frame | Send part of a request, then a complete multi-frame replacement with the same `seq`. Only the replacement executes, once. Repeat with an unexpected index inside the replacement: neither executes. |
| Medium | Reset fencing | All | Settle queued host Output before reset; also reset with a request executing, with a response pending and, where multi-frame, with each partly transferred. Nothing old survives, any sibling is unaffected and the next START is accepted. |
| Medium | IN clear | All | Clear IN while idle and while responses are pending or partly delivered. Include a validated host result whose final ACK was not recorded by the device and an uncertain clear. Verify undelivered responses are invalidated, a frame started before the clear is not retransmitted after the cleared toggle state, no later frame is sent, late completions cannot affect newer work, and the host resumes at a known report boundary. Retry an uncertain clear once; if it remains uncertain, require a confirmed new USB session. |
| Medium | OUT clear | All | Clear OUT with partial and complete-but-unconfirmed requests. Verify partial messages are discarded, no affected request is replayed, affected channels are reset before reuse, and an uncertain clear follows the bounded retry and new-session rule. |
| Medium | Lost host completion | All | Cancel a read, change readers, and drop the host completion after an ACKed END. The device releases the response once; the host treats the result as unknown and resets. |
| Low | Polling cost | All | Measure frame opportunities and sibling wait time for short, typical and maximum messages. |

**Applies to.** *Multi-frame* means a channel whose largest request or
response exceeds 60 bytes; *multi-channel* means an adapter with at least
two channels. A scenario outside a product's scope is Not Applicable to
that product, but MUST still pass on a qualification fixture for the
claimed OS and backend. Run each scenario at the smallest and largest
`max_message_size` the product advertises.





**Performance.** OHBP sets no throughput or latency threshold. A product
performance claim MUST state its workload, configuration and measured
result. Compare configurations only with the same clocks, payloads, USB
speed and polling interval.

**Freeze gate.** A minor MUST NOT be frozen until it passes the
[freeze gate](openhidbus-conformance.md#freeze-gate), including the
[Windows HIDClass gate](openhidbus-conformance.md#windows-hidclass-gate)
for 0.2. Every applicable High and Medium scenario MUST pass for each OS and
backend named in a compatibility claim; a failure prohibits that claim.
Low scenarios MUST be measured and explained. An ambiguous result is
Unverified, never Pass or Not Applicable.

## Extending OHBP

**Command allocation** is global:

| Range | Use |
| --- | --- |
| `0x00` | Reserved |
| `0x01..0x1f` | Reserved for adapter-wide commands; unusable until a revision defines an adapter data report to carry them |
| `0x20..0x3f` | I²C |
| `0x40..0x5f` | SPI |
| `0x60..0xef` | Future families, each in the range of its report-ID block |
| `0xf0..0xff` | Reserved |

Every unassigned command returns UNKNOWN_COMMAND; a range is not
permission for private reuse.

**Adding a bus family** requires an approved specification change before
any binding ships: a `0x20`-aligned 32-ID report block in `0x60..0xFF`,
matching command codes below `0xf0` (`0xE0..0xEF` for block
`0xE0..0xFF`), a channel count in Device Identity reserved bytes, a
family chapter with a bounded INFO layout (`controller_state` and
[channel reset](#channel-reset)), explicit transaction/error/safety
rules, and conformance vectors. Existing report IDs, feature bits and
command codes are never repurposed. A new family always needs a new major
version (or a new major-0 profile), because older hosts reject a
descriptor with report IDs they do not know; see the
[layout extension policy](#layout-extension-policy) and the
[extension guide](../docs/extending.md). Open questions and
freeze gates are tracked in [open questions](../docs/open-questions.md)
and [Conformance coverage](#conformance-coverage).

## Specification and ownership

OHBP is specified in four normative documents. This document is the
authoritative wire contract; the companions are normative for their own
role and cannot change or relax it:

| Document | Owns |
| --- | --- |
| This document | Report ID allocation, Device Identity, [message framing](#messages-and-frames), the [I²C](#i²c-channels) and [SPI](#spi-channels) channel definitions, shared channel rules (commands, versions, diagnostics, transactions, results, state, reset, timing), HID binding and security considerations |
| [Host implementation reference](openhidbus-host.md) | Interface identification and trust, request building, INFO and response validation, ownership and ID choice, clock writes, waits and unknown completion, the host reset procedure, recovery limits and host conformance |
| [Device implementation reference](openhidbus-device.md) | I²C acquisition, stretch timing, bus errors, safe resume, SPI exchange and abort sequence, reset execution, channel scheduling including delivery detection, and device conformance |
| [Conformance coverage](openhidbus-conformance.md) | Vector naming and report-visible vector groups |

Each rule lives in one owning section; the overview, summaries and
examples never override it. Everything under [`docs/`](../docs/), the
[examples](../examples/README.md) and the
[conformance fixtures](../tests/conformance/README.md) is non-normative
and never defines the wire. API compatibility and wire conformance need
separate evidence.

When a rule changes, edit its owning section first, then only the links,
examples, fixtures and tests it affects; never copy layouts or rules into
summaries. Wire changes need matching peers and independently reviewed
conformance vectors; see [Project status](../docs/status.md).
