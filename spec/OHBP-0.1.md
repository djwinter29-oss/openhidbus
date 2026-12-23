# OpenHIDBus Protocol (OHBP) 0.1 Draft

Experimental proposal, not an approved USB standard. This document is the
wire authority for this draft. Assignments are provisional. The core defines
messages and bus effects; the HID binding below carries those messages.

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
bits are reserved: send zero and reject nonzero in 0.1 unless noted.

## Core messages

A message consists of this fixed header and exactly `length` body octets.
The binding supplies the message boundary. Offsets are from the first octet.

| Offset | Type | Field | Meaning |
| --- | --- | --- | --- |
| 0 | bytes[4] | magic | ASCII `OHBP` (`4f 48 42 50`) |
| 4 | u8 | major | 0 |
| 5 | u8 | minor | 1 |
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

0.1 speaks exactly `(0,1)`. Discovery starts with INFO using this header.
A different version in an otherwise recognisable request gets VERSION in
the device's supported envelope, echoing command and ID. Hosts MUST stop
on VERSION or a version mismatch, not guess a compatible layout. Future
compatible revisions SHOULD retain the 0.1 profile, allocate new commands
or opt-in capabilities and never silently reinterpret old values.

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

INFO, CAPS and SPEED are mandatory. One logical controller per advertised
bus: `bus=1` I²C, `bus=2` SPI; `buses` is the nonempty OR of these values.
Queries select exactly one. `device` is an opaque implementation-assigned
stable adapter identifier, all zero if unavailable. It is not authentication
or guaranteed unique. USB VID/PID and strings are transport metadata only.
Both millisecond limits are nonzero; see timing below. Discovery values
MUST remain constant until reset or disconnect.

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

Use a vendor-defined Application collection, provisional usage page
`0xff00`, usage `0x01`. This tuple is **not** globally allocated to OHBP.
Hosts SHOULD require user selection or trusted device configuration before
probing; check descriptor shape and INFO, not VID/PID alone. Implementers
must use USB identifiers they are entitled to use.

Use numbered interrupt Output reports (host to device, ID 1, usage 2)
and interrupt Input reports (device to host, ID 2, usage 3). One fixed
size per direction from the descriptor; no Feature report or control-only
fallback required by this profile. Sizes `R` include the one-byte ID.
Normalize host API prefixes exactly once. The descriptor's Report Count
counts **data bytes excluding the ID** for Report Size 8.

Example full-speed descriptor (hex, 63 data bytes in each direction):

```text
06 00 ff 09 01 a1 01
15 00 26 ff 00 75 08
85 01 09 02 95 3f 91 02
85 02 09 03 95 3f 81 02
c0
```

Baseline recommendation: `R=64` each way, one report per 64-byte
full-speed interrupt packet with suitable endpoints. This is **not**
a universal HID limit. Use the actual Report Count (wider item if needed)
and endpoint configuration. This draft permits `19 <= R <= 65535`
subject to USB speed, stack and host limits. Larger reports may require
multiple packets; verify them separately. Never derive R from packet size.

### Fragment layout

| Offset | Type | Field |
| --- | --- | --- |
| 0 | u8 | Report ID |
| 1 | u16 | Core transaction ID |
| 3 | u16 | Byte offset in core message |
| 5 | bytes[R-5] | Core slice followed by zero padding |

Let `C=R-5`. Each message starts at offset zero with the entire header.
Compute `T=14+length` from that header; the HID binding limits **T** to
65535, so maxima for combined I²C writes, plain writes, reads and SPI are
respectively 65513, 65515, 65521 and 65515 data bytes before device limits.
For each report take `min(C,T-offset)` bytes, then require all remaining
bytes zero. Next offset is previous offset plus bytes taken. End exactly
at T; no terminator, no packing two messages, no empty final fragment.
At baseline C is 59. Padding is not part of the core body.

Require exact R, correct report direction, matching nonzero outer and
inner IDs, contiguous offsets strictly below T and unchanged ID throughout.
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
  serialize through the last response fragment. Use exclusive open or a
  shared lock/broker; if ownership cannot be established, fail locally.
  HID alone does not isolate processes. Concurrent uncoordinated use is
  unsupported. Devices MUST NOT interleave operations; discard new requests
  during execution or response transmission.
* Choose a nonzero initial ID, then increment for each new request,
  wrapping `65535` to 1. A device retains the most recent completed core
  request ID, including command errors, until replaced or reset. Reject
  immediate reuse with DUPLICATE regardless of payload; do not replay
  cached data. This is not general deduplication. Hosts MUST NOT retransmit
  an uncertain transfer. On an initial INFO collision use a fresh ID.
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
* Should future profiles negotiate minor versions, multiple controllers
  or richer capability combinations instead of a common set of limits?
* Which report sizes and interrupt OUT paths work across actual host
  backends? Is a SET_REPORT fallback needed?
* Would a session nonce, explicit resynchronisation or bounded result
  cache justify its RAM and state cost after a lost reply?
* What clock tolerances, SPI select timing, boot discovery deadlines and
  safe I²C recovery policies can be specified across controllers?
* Are explicit shared-access coordination and stricter SPI polarity
  constraints needed for adapters wired to multiple targets?
* Which published `smbus2` and `spidev` API versions should define the
  Python compatibility baseline, and how should Linux bus/device selectors
  map to discovered HID adapters without implying a physical bus number?
