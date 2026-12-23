# OpenHIDBus Protocol

OpenHIDBus Protocol (OHBP) defines a vendor-neutral protocol for I²C and SPI
master operations over USB HID. This document is the normative reference for
the current protocol design. It is a proposed open protocol, not an approved
or officially recognised USB standard. The core defines messages and bus
effects; the HID binding below carries those messages. Project implementation
and release status is tracked separately in [Project status](../docs/status.md).

This design defines I²C and SPI master operations as its initial interface
families. Other families, such as 1-Wire or debug interfaces, are not defined
here. Adding one requires an explicit protocol revision covering its
identifiers, discovery, commands, transaction semantics, errors, safety
constraints and conformance tests. Implementations MUST NOT infer support
from reserved values or reuse existing I²C/SPI commands for another interface.

## Reading the contract

MUST and MUST NOT are requirements and prohibitions. SHOULD and SHOULD NOT
are recommendations that can be set aside only with understood consequences.
MAY denotes an option. These uppercase terms follow RFC 2119 and RFC 8174.
Layouts, numeric assignments and state transitions are normative unless
labelled example, rationale, implementation-specific or open. An optional
feature becomes binding when advertised. Examples do not add requirements.

All numbers are unsigned little-endian; `u8`, `u16`, `u32` occupy 1, 2, 4
octets. `bytes[n]` is exactly n octets in transmission order. No alignment,
implicit terminators or native structures. `0x` denotes hexadecimal. Bits
are numbered from zero at the least significant bit. Unassigned fields and
bits are reserved: send zero and reject nonzero in the current design profile
unless noted.

## Core messages

A message consists of this fixed header and exactly `length` body octets.
The binding supplies the message boundary. Offsets are from the first octet.

| Offset | Type | Field | Meaning |
| --- | --- | --- | --- |
| 0 | bytes[4] | magic | ASCII `OHBP` (`4f 48 42 50`) |
| 4 | u8 | major | 0 in the current design profile; release-assigned otherwise |
| 5 | u8 | minor | 0 in the current design profile; release-assigned otherwise |
| 6 | u8 | kind | 0 request, 1 response |
| 7 | u8 | command | Table below; echoed even on error |
| 8 | u16 | id | Nonzero host transaction identifier, echoed |
| 10 | u16 | length | Body only, excludes header and HID padding |
| 12 | u8 | status | Zero in requests; result in responses |
| 13 | u8 | reserved | Zero |

Receivers MUST validate the envelope, version, command, exact body shape,
values and capabilities before bus access. Check sums and products in a
wide enough type **before** allocation, indexing or narrowing. Reject
truncation and trailing data. A malformed response MUST NOT be interpreted
as success. Discard messages without a complete header, matching magic,
expected direction or usable ID; never respond to a response. For a
recognisable request return the applicable error below. A rejected request
MUST NOT change bus state.

An ordinary response MUST echo the request's major/minor version, command
and transaction ID. Transaction IDs are scoped to one HID interface; the
interface and ID together identify a transaction. A VERSION response MUST
use the device's supported major/minor version while echoing the command and
ID. Hosts MUST accept a response with a different version only when its
status is VERSION; they MUST reject other mismatched responses.

The current protocol design uses major/minor `(0,0)`. This fixed value
identifies the unversioned design profile, not a `0.0.0` release or a
revision of this document. It cannot distinguish incompatible design edits.
Discovery starts with INFO using this header. A different version in an
otherwise recognisable request gets VERSION in the device's supported
envelope, echoing command and ID. Hosts MUST stop on VERSION or a version
mismatch, not guess a compatible layout.

For released protocol versions, compatible additions SHOULD use a new minor
version without silently changing existing meanings; incompatible changes
require a new major version. Release patch numbers do not appear on the wire
and MUST NOT change wire behavior.

### Commands and discovery

Fields appear left to right. `-` means empty. Success bodies only:

| Command | Request body | Response body |
| --- | --- | --- |
| `0x01 INFO` | - | `device:bytes[16], buses:u8, fragment_ms:u16, operation_ms:u16` |
| `0x02 CAPS` | `bus:u8` | `features:u16, max_write:u16, max_read:u16, max_exchange:u16, speed_count:u8, cs_count:u8` |
| `0x03 SPEED` | `bus:u8, index:u8` | `hz:u32` |
| `0x10 I2C_WRITE` | `i2c, w:u16, data:bytes[w]` | - |
| `0x11 I2C_READ` | `i2c, r:u16` | `data:bytes[r]` |
| `0x12 I2C_WRITE_READ` | `i2c, w:u16, r:u16, data:bytes[w]` | `data:bytes[r]` |
| `0x20 SPI_EXCHANGE` | `spi, n:u16, tx:bytes[n]` | `rx:bytes[n]` |

INFO, CAPS and SPEED are mandatory. Each OHBP HID interface represents one
independently usable physical bus controller. Its `buses` field MUST contain
exactly one bit: `0x01` for I²C or `0x02` for SPI. `CAPS.bus` and
`SPEED.bus` MUST match that interface's bus type. A device with multiple
controllers exposes one OHBP HID interface per controller; controllers of
the same type use separate interfaces as well. Interfaces belonging to the
same adapter MUST report the same `device` identifier. This field is an
opaque implementation-assigned stable adapter identifier, all zero if
unavailable; it is not authentication or guaranteed unique. USB VID/PID,
interface number and strings are transport metadata. Each controller
interface MUST have a distinct USB interface number. Both millisecond limits
are nonzero; see timing below. Discovery values MUST remain constant until
reset or disconnect.

For each supported bus query CAPS, then SPEED for indices `0` through
`speed_count-1`. Each list is nonempty, strictly increasing and contains
positive nominal bus clock rates in Hz. A transfer selects an index in
that bus's list. Never substitute another setting. Actual clock tolerance
is implementation-specific and SHOULD be documented. All advertised
combinations MUST work within the stated limits, subject to runtime errors.

| Bus | Feature bits | Data byte limits | Selects |
| --- | --- | --- | --- |
| I²C | 0: ten-bit addressing; 1: combined write-read | `max_write` and `max_read` positive; `max_exchange=0` | `cs_count=0` |
| SPI | 0: LSB first; 1: active high; bits 4,5,6,7: modes 0,1,2,3 respectively (at least one) | `max_exchange` positive; other limits zero | `cs_count` positive |

Other bits are reserved. I²C write and read and SPI exchange are mandatory
for the corresponding bus. Combined transfers use both independent maxima,
not their sum as a single limit. Limits exclude command fields. Each maximum
MUST fit the binding in both directions, including the longest enabled
prefix. Hosts MUST reject inconsistent discovery data and MUST NOT split
an oversized bus operation into smaller transactions.

### I²C master

`i2c` = `speed:u8, mode:u8, address:u16`. Mode 0 selects a seven-bit
unshifted address `0x08..0x77` (reserved ranges excluded); mode 1 selects
ten-bit `0..0x3ff` and requires feature bit 0. No R/W bit in the field.
Other modes are invalid. Each present count MUST be positive and at most
the corresponding maximum. Apply the selected configuration before START.

Successful bus sequences (`S` START, `Sr` repeated START, `P` STOP):

| Operation | Sequence |
| --- | --- |
| Write | S, address-write, w bytes, P |
| Read | S, address-read, r bytes, P |
| Combined (feature bit 1) | S, address-write, w bytes, Sr, address-read, r bytes, P |

Seven-bit address phases send `(address << 1) | direction` (write 0,
read 1). Ten-bit address-write sends `11110 A9 A8 0` then `A7..A0`;
standalone ten-bit read first sends that write address then Sr. Ten-bit
address-read after Sr sends only `11110 A9 A8 1`.

Require target ACK after every address and written octet. On NACK abort
with ADDRESS_NACK or DATA_NACK; never start the second phase after failure.
The master ACKs all but the last received byte and NACKs the last normally.
No intermediate STOP, other command or automatic retry is permitted.
Issue STOP on failure if still in control and possible. After arbitration
loss release the lines without STOP. Report BUS_TIMEOUT on stalled progress
at the execution deadline. If not safe to resume, reject new transfers with
BUS_BUSY until idle or reset. Recovery is implementation-specific; document
it and avoid unsolicited clocks on shared buses. No remote recovery command.

### SPI master

`spi` = `speed:u8, mode:u8, flags:u8, cs:u8`. Mode is `2*CPOL + CPHA`
in `0..3` and MUST be advertised. CPOL sets idle clock level; CPHA 0
samples on the leading edge, 1 on the trailing edge. Flags bit 0 selects
LSB first instead of MSB first within each byte; bit 1 selects active-high
instead of active-low select. Set bits require corresponding features.
`cs` is a logical index below `cs_count`; physical mapping is board-specific.

Require `1 <= n <= max_exchange`. Configure clock, order and polarity
while deselected. Assert only the requested select once, clock exactly
`8*n` cycles full duplex in byte order on success, then deassert. Return
one byte per transmitted byte. The host supplies any dummy bytes. Gaps
between bytes are allowed; no guaranteed cadence or select hold across
commands. On failure stop clocking and deassert before replying. A target
that does not drive valid data need not cause a detectable controller error.

### Results

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire operation completed; exact success body required |
| `0x01 MALFORMED` | Invalid envelope, reserved bits, length or fragment sequence |
| `0x02 VERSION` | Incompatible protocol version |
| `0x03 UNKNOWN_COMMAND` | Unassigned command |
| `0x04 UNSUPPORTED` | Absent bus, optional feature, mode or speed setting |
| `0x05 INVALID` | Invalid enum, address, select, zero count or SPEED query index |
| `0x06 LIMIT` | Exceeds advertised or binding capacity |
| `0x07 BUS_BUSY` | Bus unavailable before start |
| `0x08 DUPLICATE` | Last completed request ID reused |
| `0x09 FRAGMENT_TIMEOUT` | Incomplete request expired before execution |
| `0x10 ADDRESS_NACK` | I²C address phase rejected |
| `0x11 DATA_NACK` | I²C data byte rejected |
| `0x12 ARBITRATION_LOST` | Lost I²C bus ownership |
| `0x13 BUS_TIMEOUT` | Execution deadline reached |
| `0x14 BUS_ERROR` | Other controller failure during execution |
| `0x15 INTERNAL` | Device failure; effects unknown |

Errors `0x01..0x09` have empty bodies and do not execute the submitted
operation (an earlier duplicate may have executed). `0x10..0x14` carry
`sent:u16, received:u16` only. Counts are confirmed complete data bytes,
excluding addressing, counting only ACKed writes on I²C and complete pairs
on SPI (equal counts). Use `0xffff` for an unknown count; otherwise never
exceed the request. No partial read data is returned. INTERNAL is empty.
Even zero counts do not prove absence of side effects. Unknown statuses
are protocol failures, never success. For multiple faults, reject at the
first failed validation stage; within a stage any applicable error is valid.

## USB HID binding

Use one vendor-defined Usage Page, provisionally `0xff00`, for every OHBP
interface. The page is not globally allocated to OHBP. The report descriptor
for each interface MUST contain exactly one top-level Application
collection: usage `0x10` identifies an I²C controller and usage `0x20`
identifies an SPI controller. These usage values are provisional. Report
usages `0x02` and `0x03` identify Output and Input reports respectively.
Hosts MUST verify that descriptor usage and INFO bus type agree; descriptor
values do not authenticate a device. Hosts SHOULD require user selection or
trusted configuration before bus access and MUST not identify OHBP devices
by VID/PID alone. Implementers must use USB identifiers they are entitled to
use.

Each OHBP interface has numbered interrupt Output reports (host to device,
ID 1) and interrupt Input reports (device to host, ID 2). Each direction has
one fixed size from that interface's descriptor; the two sizes MAY differ.
No Feature report or control-only fallback is required by this profile.
Let `R_out` and `R_in` be the respective report sizes, each including the
one-byte ID.
Normalize host API prefixes exactly once. The descriptor's Report Count
counts **data bytes excluding the ID** for Report Size 8.

An I²C interface uses this descriptor template (hex, 63 data bytes in each
direction):

```text
06 00 ff 09 10 a1 01
15 00 26 ff 00 75 08
85 01 09 02 95 3f 91 02
85 02 09 03 95 3f 81 02
c0
```

An SPI interface uses the same descriptor with Application usage `09 20`
instead of `09 10`.

Baseline recommendation: `R_out=R_in=64`, one report per 64-byte
full-speed interrupt packet with suitable endpoints. This is **not**
a universal HID limit. Use the actual Report Count (wider item if needed)
and endpoint configuration. Each direction permits `19 <= R <= 65535`
subject to USB speed, stack and host limits. Larger reports may require
multiple packets; verify them separately. Never derive report size from
packet size.

### Fragment layout

| Offset | Type | Field |
| --- | --- | --- |
| 0 | u8 | Report ID |
| 1 | u16 | Core transaction ID |
| 3 | u16 | Byte offset in core message |
| 5 | bytes[R-5] | Core slice followed by zero padding; `R` is the size for this report direction |

Let `C=R-5` for the report direction. Requests use `R_out`, responses use
`R_in`. Each message starts at offset zero with the entire header. Compute
`T=14+length` from that header; the HID binding limits **T** to
65535, so maxima for combined I²C writes, plain writes, reads and SPI are
respectively 65513, 65515, 65521 and 65515 data bytes before device limits.
For each report take `min(C,T-offset)` bytes, then require all remaining
bytes zero. Next offset is previous offset plus bytes taken. End exactly
at T; no terminator, no packing two messages, no empty final fragment.
At baseline C is 59. Padding is not part of the core body.

Require the exact report size for this interface and direction, correct
report direction, matching nonzero outer and inner IDs, contiguous offsets
strictly below T and unchanged ID throughout.
Discard wrong-size, wrong-report-ID and uncorrelatable reports. An orphan
continuation is discarded. During assembly a conflicting offset or ID
aborts that assembly: discard the offending report, return MALFORMED for
the original identifiable request or fail the host exchange. For bad
padding return MALFORMED if correlatable. Never dispatch an incomplete
request. Hosts MUST also match response command, version and transaction
ID before accepting a result.

Devices MUST bound storage before copying a body. If T exceeds the binding
limit, reject immediately with LIMIT. For an otherwise well-framed request
too large to store, consume and validate the remaining slices without
buffering their data, then return the applicable command or size error.
No allocation proportional to an unchecked length is required.

### Ownership, timing and recovery

* One host owner and one outstanding request per interface. Hosts MUST
  serialize requests through the last response fragment on that interface.
  Use exclusive open or a shared lock/broker; if ownership cannot be
  established, fail locally. HID alone does not isolate processes.
  Concurrent uncoordinated use of one interface is unsupported.
* Independent controller interfaces MUST maintain separate request
  assembly, response state, transaction-ID history and deadlines. A device
  MUST permit simultaneous bus execution on independent controllers; it
  MUST NOT serialize their bus-active intervals solely because of OHBP.
  USB packets and response fragments may be interleaved across interfaces.
  Controllers sharing a physical bus or other exclusive hardware resource
  are not independent and MUST be exposed through one interface.
  Multiple I²C target addresses or SPI chip selects on one controller use
  that same interface and are serialized; OHBP does not promise concurrent
  transactions on one controller.
* Choose a nonzero initial ID per interface, then increment for each new
  request on that interface, wrapping `65535` to 1. A device retains the
  most recent completed core request ID per interface, including command
  errors, until replaced or reset. Reject immediate reuse with DUPLICATE
  regardless of payload; do not replay cached data. This is not general
  deduplication. Hosts MUST NOT retransmit an uncertain transfer. On an
  initial INFO collision use a fresh ID on that interface.
* `fragment_ms` is the maximum gap between consecutive fragments of one
  message. At expiry discard partial state; the device sends
  FRAGMENT_TIMEOUT for an identifiable partial request. Hosts fail locally
  on incomplete responses. `operation_ms` bounds execution from complete
  request receipt to result ready, including cleanup. Device limits MUST
  account for the slowest supported maximum transfer. USB delivery and
  host scheduling are extra; hosts SHOULD allow documented margin and
  MUST bound waits. Initial INFO uses a finite implementation-specific
  host deadline because the limits are not yet known.
* Timeout, disconnect, reset or invalid reply after submission means
  **completion unknown** unless a definitive result was received. USB
  cancellation does not undo a bus action. Surface this separately from
  a reported bus timeout. Stop issuing transfers, close and resynchronise:
  ensure prior activity has ceased and stale reports cannot be accepted
  (reset/reconnect if necessary), reacquire ownership, run INFO and
  rediscover capabilities. Do not reuse cached configuration or blindly
  repeat writes. On reset devices MUST discard protocol state, release
  bus resources safely and start idle; on disconnect abandon pending
  exchanges and return outputs to a safe state as hardware permits.

  ## Host library API profiles

  The wire protocol above is language- and API-independent. The planned host
  libraries additionally target source-level familiarity with established
  ecosystem APIs; these library profiles do not change the wire format or
  require firmware to implement a host language. The separate
  [host API profile](host-api.md) describes the intended Python
  `smbus2`/`spidev` compatibility surfaces and .NET `System.Device.I2c` /
  `System.Device.Spi` integration. These are plans, not implemented
  compatibility claims. Unsupported operations MUST fail explicitly; libraries
  MUST NOT simulate them by changing bus effects or silently weakening
  semantics. API-level compatibility and protocol conformance are separate
  claims and require separate evidence.

## Open design questions

Non-normative; changes need review and new vectors before adoption.

* How should independent vendors avoid usage collisions and identify
  adapters without exposing persistent tracking IDs?
* Should future profiles negotiate minor versions or richer capability
  combinations instead of a common set of limits?
* How should hosts associate per-controller HID interfaces when the device
  identifier is unavailable or duplicated?
* Are any cross-controller coordinated transactions needed, or should each
  interface remain an independent transaction domain?
* Which report sizes and interrupt OUT paths work across actual host
  backends? Is a SET_REPORT fallback needed?
* Would a session nonce, explicit resynchronisation or bounded result
  cache justify its RAM and state cost after a lost reply?
* What clock tolerances, SPI select timing, boot discovery deadlines and
  safe I²C recovery policies can be specified across controllers?
* Are explicit shared-access coordination and stricter SPI polarity
  constraints needed for adapters wired to multiple targets?
* How should future interface families such as 1-Wire or debug interfaces
  extend bus discovery, capabilities and command framing, and what additional
  safety controls do those interfaces require?
* Which published `smbus2` and `spidev` API versions should define the
  Python compatibility baseline, and how should Linux bus/device selectors
  map to discovered HID adapters without implying a physical bus number?
