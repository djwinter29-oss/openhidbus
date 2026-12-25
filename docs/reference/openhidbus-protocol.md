# OpenHIDBus protocol reference

This reference describes an evolving design with a reordered Device
Identity and I²C INFO layouts, read-only channel INFO, clock and reset
commands in the data stream, START-based recovery, and ignored unused frame
bytes. It is not a replacement for the authoritative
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
| Receiver | Validate frames, buffer and reassemble within channel limits, and deliver only complete messages |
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
[recovery](#recover).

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

The receiver buffers and reassembles frames in index order for each channel
and direction. It delivers the complete message to the channel stream
protocol, which does not need to handle HID framing. Unused fragment bytes
are not part of the message.

As an exception to waiting for the complete message, an Output START can
request an abort of earlier work during [recovery](#recover).
It does not execute the replacement before that message is complete.

![Reassembly for one channel and direction: the receiver buffers the message until END, then delivers it complete. A valid START within capacity can replace a partial message; an error discards it. Output START can request abort before buffering completes.](../diagrams/hid-message-reassembly.svg)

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

### Recover

In either direction, a valid START within capacity can replace a partial
message. On a busy channel, an Output START also supersedes the previous
request and requests an abort of active work; an Input START does not
abort bus work.

![Output START recovery on a busy channel: the sender settles earlier Output, then the receiver reassembles the replacement and aborts active work. Execution requires the complete message and safe cleanup; if safety cannot be established by the deadline, the channel is inhibited.](../diagrams/channel-start-recovery.svg)

The sender must stop and settle earlier Output so none arrives after START;
the backend must preserve report boundaries and per-channel frame order.

The channel's `operation_ms` bounds abort and cleanup from acceptance of
START. By that deadline, the receiver must establish safety or publish
inhibition and prevent execution. If cleanup cannot make the controller
safe, the channel remains inhibited. A later START must not extend an
existing deadline for the previous operation or its cleanup. This bound
excludes USB delivery and sender latency; the sender uses its own finite
wait. Inhibition does not mean a stuck bus or controller has physically
stopped.

Abort cannot undo bus effects. The previous operation may have completed or
partially executed, so its outcome can remain unknown; the sender must not
replay it automatically. Independent channels remain usable. A transport
failure can also prevent the replacement message from arriving in full.
The channel stream protocol defines how to identify stale messages and
communicate operation results.

If the sender cannot establish that earlier Output is settled, cannot send
the new START, or cannot recover ordered Input when acting as receiver, it
stops using the affected channel and reports the failure and any unknown
completion. If the affected channel cannot be identified, it stops Output
on the interface. A fresh USB session or external recovery requires
explicit user action; reopening a handle alone is not proof of recovery.

This differs from the current specification, where START does not abort
accepted work and a busy channel discards requests.

### Ownership and reconnection

On an ownership change, the new owner must establish exclusive channel
ownership, fence earlier Output and prevent stale Input from affecting a
new operation. If it cannot, it must not use the channel.

After a USB reset or reconnect, the channel owner reacquires ownership and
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

An I²C channel uses [HID message framing](#hid-message-framing) to carry
I²C-specific messages. The request identifies a target address and gives
write and read counts. The response carries the result, progress counts
and, on a successful read, the received bytes. Each request describes one
complete I²C transaction.

### I²C channel INFO

Channel `i` uses read-only Feature report `0x20 + 2i` for INFO. It reports
the channel's capabilities, limits, clock and state. The layout reorders
fields and removes the standard-clock bitmask and reset-write field from
the current specification, so it is wire-incompatible. Matching peers need
the revised profile; its signature and version remain unassigned. The
stream-reset semantics remain to be resolved.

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
| 18 | 4 | `counter_resets` | Completed reset count in the current USB session; stream confirmation unresolved |
| 22 | 4 | `counter_transactions` | Best-effort count of requests that reached execution |
| 26 | 4 | `counter_tx_bytes` | Best-effort count of confirmed I²C write data bytes |
| 30 | 4 | `counter_rx_bytes` | Best-effort count of confirmed I²C read data bytes |
| 34 | 4 | `counter_faults` | Best-effort count of executed requests answered `0x12..0x15` |
| 38 | 4 | `counter_discards` | Best-effort count of selected discarded Output reports, frames and messages |
| 42 | 22 | `reserved` | Zero |

The current specification uses Feature writes for reset and clock changes;
this design instead places those commands in the channel stream. Their
message formats remain undefined. The specification calls `counter_resets`
`reset_epoch` and uses it as the transaction epoch. How the stream reset
confirms `counter_resets` and relates it to that epoch remains to be
defined; neither the count nor the transaction epoch may wrap within a USB
session.

Seven-bit addressing, write and read are mandatory. The capabilities also
combine: bits 0 and 1 allow ten-bit write-read, and bits 0 and 2 allow
ten-bit probing.

INFO does not enumerate the clock rates a channel accepts. The stream
clock command and its success and error responses remain undefined;
support for every rate in the allowed range must not be assumed.

**Limits and state.** `max_write` and `max_read` are positive and each
fits within `max_message_size - 12`; the message limit is 13 to 1022 bytes.
`operation_ms` is nonzero, `clock_hz` is 1 to 1,000,000, and a nonzero
`stretch_ms` cannot exceed `operation_ms`. An operational channel does not
guarantee that the bus is available or a target is present. The current
specification calls `state` `controller_state`.

The five diagnostics counters are best-effort `u32` values that wrap
modulo 2³²; they are not proof of an operation's outcome. TX counts
acknowledged I²C write data bytes; RX counts complete read data bytes,
including the final byte when the controller sends NACK. Both exclude
address and HID framing bytes. They may include confirmed progress from
failed or superseded operations, but never estimated progress. Channel
reset does not clear them.

The treatment of transaction, fault and discard counts for superseded
requests remains to be defined. The current specification calls those
fields `transactions`, `faults` and `discards`; it has no byte counters.
For its definitions and validation and timing rules, see
[I²C INFO](../../spec/openhidbus-protocol.md#i²c-info-capabilities),
[transaction limits](../../spec/openhidbus-protocol.md#i²c-transaction-limits),
[execution budget](../../spec/openhidbus-protocol.md#execution-budget) and
[channel diagnostics](../../spec/openhidbus-protocol.md#channel-diagnostics).
The byte-counter proposal is described separately in the
[specification](../../spec/openhidbus-protocol.md#unassigned-profile-proposal-i²c-info-and-byte-counters).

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
