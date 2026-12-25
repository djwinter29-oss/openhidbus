# OpenHIDBus protocol reference

This reference describes an evolving design with a reordered Device
Identity layout, read-only channel INFO, clock and reset commands in the
data stream, START-based recovery, and ignored unused frame bytes. It is not
a replacement for the authoritative
[protocol specification](../../spec/openhidbus-protocol.md); these changes
are not part of the current wire specification.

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

## HID message framing

HID message framing carries I²C and SPI channel messages in both
directions. The data report ID selects the channel, and each channel
maintains its own transport state. Its stream protocol (I²C or SPI in the
current profile) defines the message contents and whether a reply is
required.

![A sender divides a message into HID frames, and the receiver reassembles the complete message before passing it to the channel stream protocol.](../diagrams/hid-message-flow.svg)

### Responsibilities

| Role | Responsibility |
| --- | --- |
| Sender | Split messages into frames and coordinate their order for each channel and direction |
| Receiver | Validate frames, reassemble within channel limits and deliver only complete messages |
| HID backend | Preserve report boundaries and per-channel ordering, or report that it cannot |
| Channel stream protocol | Define message contents, replies, IDs, results, safe abort and reset behavior |

For Output reports, the host sends and the adapter receives. For Input
reports, their roles are reversed. Framing alone does not guarantee bus
execution: a timeout, a completed HID write or a valid frame is not proof
that a transaction succeeded.

### Message boundaries

Each message runs from START through END. The sender must prevent messages
from interleaving on the same channel and direction. Frames from different
channels may interleave, so independent channels can proceed concurrently.
A new START may supersede an incomplete message for
[recovery](#recovery-with-start).

These boundaries provide ordering, not guaranteed delivery, execution,
rollback or safe replay. The channel stream protocol defines how messages
relate to bus transactions and exchanges.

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
the frame header. The specification calls `frame_flags` `flags` and
`fragment_length` `valid_length`; the layout is unchanged.

START marks the first frame and END marks the last. A single-frame message
sets both flags. Each non-final frame carries 60 message bytes; the final
frame carries 1 to 60 message bytes. The receiver validates
`fragment_length` and ignores the remaining bytes in the fragment area,
regardless of their values. Senders must initialize the entire report and
must not expose stale or sensitive data in unused bytes.

Unlike this design, the current specification requires unused bytes to be
zero and rejects nonzero values. This change requires matching peers and
updated conformance cases. Frames carry neither a version nor a direction:
the Device Identity report supplies the version, and the HID report type
supplies the direction.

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

Frames are reassembled in index order for each channel and direction.
Unused fragment bytes are not part of the message.

![Reassembly for one channel and direction: a valid START within capacity begins or replaces a message, a valid END delivers it, and an error discards the partial message. A continuation without a partial message is discarded.](../diagrams/hid-message-reassembly.svg)

The channel's `max_message_size` limits the reassembled message, excluding
report IDs and frame headers. Reaching that limit without END discards the
partial message. The current profile permits at most 1022 message bytes in
at most 18 frames. See the specification's
[reassembly and capacity](../../spec/openhidbus-protocol.md#reassembly)
rules; its unused-byte requirement differs as noted above.

For example, after accepting `01 00 3c`, a receiver discards the partial
message if it receives `04 01 3c` on the same channel and direction: `04`
sets a reserved flag bit. Later continuations are discarded until a valid
START within capacity arrives.

## Channel recovery and control

Framing defines message boundaries; the channel stream protocol defines
operation results and reset behavior. Recovery must also protect against
earlier writes and stale responses.

### Recovery with START

Before sending a new START, the host stops and settles earlier Output
writes for that channel so none can arrive after it. The backend must
preserve report boundaries and per-channel frame order.

On a busy channel, a valid Output START within capacity supersedes the
previous request. The device abandons any partial request, requests an
abort of active work and starts reassembling the new message. Abort may
begin before the replacement is complete. The new operation cannot execute
until its complete message has arrived, the old operation has stopped and
the controller is safe to use. If cleanup cannot make it safe, the channel
remains inhibited and the replacement is not executed.

The channel's advertised `operation_ms` bounds abort and cleanup from
acceptance of the new START. By that deadline, the device must either
establish safe operation or publish inhibition and prevent the replacement
from executing. A later START must not extend a deadline already running
for the previous operation or its cleanup. This bound excludes USB delivery
and host latency; the host uses its own finite wait. Inhibition does not
mean a stuck bus or controller has physically stopped.

Abort cannot undo bus effects. The previous operation may have completed or
partially executed, so its outcome can remain unknown; the host must not
replay it automatically. Independent channels remain usable. A transport
failure can also prevent the replacement message from arriving in full.
The channel stream protocol defines how to identify stale messages and
communicate operation results.

If the host cannot establish that earlier Output is settled, cannot send
the new START, or cannot recover ordered Input, it stops using the affected
channel and reports the failure and any unknown completion. If the
affected channel cannot be identified, it stops Output on the interface.
A fresh USB session or external recovery requires explicit user action;
reopening a handle alone is not proof of recovery.

This differs from the current specification, where START does not abort
accepted work and a busy channel discards requests.

### Ownership and reconnection

On an ownership change, the new owner must establish exclusive channel
ownership, fence earlier Output and prevent stale Input from affecting a
new operation. If it cannot, it must not use the channel.

After a USB reset or reconnect, the host reacquires ownership and
rediscovers the adapter and channel. The backend must not deliver reports
from an earlier USB session into the new one. Unresolved operations remain
completion unknown and are not replayed automatically.

### Channel control

Each channel's INFO Feature report is read-only. Clock and reset commands
use that channel's data stream; their layouts, replies and error handling
remain undefined. The channel stream protocol must also define reset
behavior when the stream cannot be used, how to distinguish a successful
reset from stale traffic and how to confirm its new epoch. Until then,
START and an INFO read alone do not prove that an epoch changed safely.

The current specification uses
[channel Feature writes](../../spec/openhidbus-protocol.md#channel-feature-writes)
for clock and reset.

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

Offsets count from the first data byte, excluding the report ID.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 4 | `signature` | Signature identifying this layout; value not yet assigned |
| 4 | 8 | `mcu_name` | Controller name, informational |
| 12 | 8 | `board_name` | Board name, informational |
| 20 | 1 | `protocol_version` | Implemented protocol version |
| 21 | 1 | `firmware_major` | Firmware major |
| 22 | 1 | `firmware_minor` | Firmware minor |
| 23 | 1 | `firmware_patch` | Firmware patch |
| 24 | 1 | `i2c_count` | Number of I²C channels |
| 25 | 1 | `spi_count` | Number of SPI channels |
| 26 | 37 | `reserved` | Zero |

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

An I²C channel uses [HID message framing](#hid-message-framing) to carry
I²C-specific messages. The request identifies a target address and gives
write and read counts. The response carries the result, progress counts
and, on a successful read, the received bytes. Each request describes one
complete I²C transaction.

### I²C channel INFO

The read-only INFO Feature report describes channel state, clock, limits
and capabilities, including ten-bit addressing, combined write-read,
supported standard clocks, bus topology and clock-stretch timing. The
exact layout and reset-related fields remain to be defined for stream-based
reset. See the current
[I²C INFO definition](../../spec/openhidbus-protocol.md#i²c-info-capabilities).

### I²C response handling

The I²C message contains a five-byte transaction ID: a nonzero sequence
byte and a four-byte little-endian channel epoch. The response echoes the
ID. The host matches the channel report ID and transaction ID before
validating the response against its request. It discards stale responses;
an invalid or unidentifiable response leaves the outcome unknown.

A replacement request uses a different ID. The host must not reuse an ID
while a stale response with that ID could still arrive; if safe reuse or a
new epoch cannot be established, it stops using the channel. START alone
does not establish a new epoch, and an epoch must not wrap within a USB
session. Reset and epoch confirmation remain to be defined for the revised
channel stream protocol.

After supersession, the device prevents unsent frames of the old response
from following the replacement response's START. An old frame already in
flight may still arrive. An OK response to the replacement confirms that
its execution began after safe cleanup, not that the earlier transaction's
outcome is known. If cleanup fails, the channel is inhibited and a complete
valid replacement receives `CONTROLLER_INHIBITED` without executing.

### Write

A write request supplies the bytes to send to the target. It is one
transaction from START through STOP.

### Read

A read request specifies how many bytes to receive. A successful response
contains the bytes read.

### Write-read and probe

A combined write-read is one transaction with a repeated START between
phases, when the channel advertises support. An address probe is also
capability-dependent.

For the current message layouts, bus sequences, limits and errors, see
[I²C channels](../../spec/openhidbus-protocol.md#i²c-channels),
[I²C data report](../../spec/openhidbus-protocol.md#i²c-data-report) and
[operations](../../spec/openhidbus-protocol.md#operations).

## SPI

An SPI channel uses [HID message framing](#hid-message-framing) to carry
SPI-specific messages. Its message has different fields from I²C. A
request selects a chip select, wire settings, directions and byte count.
One exchange asserts the select, clocks the bytes and deasserts it.

### SPI channel INFO

The read-only INFO Feature report describes channel state, clock, limits
and capabilities, including exchange size, supported modes and bit order,
chip-select count and polarity, and clock-rate bounds. The exact layout
and reset-related fields remain to be defined for stream-based reset. See
the current [SPI INFO definition](../../spec/openhidbus-protocol.md#spi-info-capabilities).

### SPI response handling

The SPI message contains a five-byte transaction ID: a nonzero sequence
byte and a four-byte little-endian channel epoch. The response echoes the
ID. The host matches the channel report ID and transaction ID before
validating the response against its request. It discards stale responses;
an invalid or unidentifiable response leaves the outcome unknown.

A replacement request uses a different ID. The host must not reuse an ID
while a stale response with that ID could still arrive; if safe reuse or a
new epoch cannot be established, it stops using the channel. START alone
does not establish a new epoch, and an epoch must not wrap within a USB
session. Reset and epoch confirmation remain to be defined for the revised
channel stream protocol.

After supersession, the device prevents unsent frames of the old response
from following the replacement response's START. An old frame already in
flight may still arrive. An OK response to the replacement confirms that
its execution began after safe cleanup, not that the earlier exchange's
outcome is known. If cleanup fails, the channel is inhibited and a complete
valid replacement receives `CONTROLLER_INHIBITED` without executing.

### Write

A write-only exchange supplies transmit bytes; received bytes are discarded.

### Read

A read-only exchange supplies a fill byte to transmit while the requested
bytes are clocked in. A successful response contains the received bytes.

### Full duplex

A full-duplex exchange sends and receives bytes simultaneously. A target
command and any dummy bytes needed for its response can be included in the
same exchange.

For the current message layouts, wire settings, limits and errors, see
[SPI channels](../../spec/openhidbus-protocol.md#spi-channels),
[SPI data report](../../spec/openhidbus-protocol.md#spi-data-report) and
[SPI exchange](../../spec/openhidbus-protocol.md#spi_exchange-0x40).
