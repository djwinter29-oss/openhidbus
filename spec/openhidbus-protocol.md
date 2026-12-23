# OpenHIDBus Protocol (OHBP) 0.1 Draft

OpenHIDBus Protocol (OHBP) is a proposed open, vendor-neutral USB HID
protocol for I²C and SPI master operations. It is not an officially
recognised USB standard. Project maturity is tracked in [Project status](../docs/status.md).

An adapter provides a common management page and separate I²C or SPI
channel pages. Each logical page maps to a HID interface; it is not itself
a USB HID Usage Page, report ID, or peripheral address. Bus requests and
responses use the selected channel interface. The management page is read
as a HID Feature report.

## Contents

[Common page](#common-page-0x00) · [I²C pages](#i²c-channel-pages) ·
[SPI pages](#spi-channel-pages) · [Examples](#wire-examples) ·
[Shared transport](#hid-interface-reference)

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

## Common page `0x00`

Open the management HID interface and read its **Feature report `0x01`**
using HID `GET_REPORT`. It contains the firmware version, adapter identity,
channel counts and page-to-interface map. There is no OHBP command,
transaction ID or fragmentation on this page. Reading it MUST NOT access
peripheral buses.

| Application usage | Report usage | Report type | Report ID | Size including ID |
| --- | --- | --- | --- | --- |
| `0x0001` | `0x0004` | Feature, read-only | `0x01` | 64 bytes |

These usages use the [vendor-defined HID Usage Page](#hid-interface-reference).

### Common Feature report layout

Offsets include the report ID. Multibyte numbers are little-endian. The
layout is fixed at 64 bytes, including zero padding. It is not a core message.

| Offset | Type | Field |
| ---: | --- | --- |
| 0 | u8 | Report ID: `0x01` |
| 1 | bytes[4] | Magic: ASCII `OHBP` (`4f 48 42 50`) |
| 5 | u8, u8 | Highest supported protocol major and minor |
| 7 | bytes[16] | `device`: stable opaque adapter identifier, all zero if unavailable |
| 23 | u8, u8, u8 | `fw_major, fw_minor, fw_patch`: firmware version |
| 26 | u8 | `i2c_count`: 0..14 |
| 27 | u8 | `spi_count`: 0..14 |
| 28 | bytes[2 * (i2c_count + spi_count)] | Page mapping entries |
| After entries | remaining bytes | Zero padding to 64 bytes |

Each two-byte entry is `logical_page:u8, interface_number:u8`.
`interface_number` is USB `bInterfaceNumber` in the active configuration,
not an endpoint, HID usage or OS path. There MUST be exactly one entry for
each advertised channel, ordered by ascending page: `0x10` through
`0x10 + i2c_count - 1`, then `0x30` through `0x30 + spi_count - 1`.
Omit a family entirely when its count is zero. Each entry MUST refer to a
distinct OHBP HID interface on the same USB device, never the management
interface. Channel IDs MUST be consecutive starting at zero within each
family. An adapter MAY have zero channels of either family, but MUST have
at least one channel in total. Numbers and wiring MUST stay stable across
reconnects while the adapter configuration is unchanged.

Hosts MUST reject a wrong report ID, magic or length, counts whose sum is
outside 1..14, nonzero padding,
missing, duplicate, reserved or out-of-order pages, repeated interface
numbers, or an entry for management itself. They MUST
verify the selected entry against the HID descriptor and channel INFO
before accessing its bus. The mapping, version, counts and identity MUST
remain stable while the active configuration is unchanged; after reset,
disconnect or reconfiguration, rediscover rather than using a cached map.
USB VID/PID, manufacturer, product and serial strings provide additional
transport-level hardware identification when available, not authenticated
identity or a required board-specific numbering scheme.
Firmware `01 02 03` denotes 1.2.3; `00 00 00` means unavailable. Firmware
is diagnostic only, never a compatibility or feature test. Device IDs are
neither authenticated nor guaranteed globally unique. Hosts MUST NOT group
or select ambiguous adapters by ID alone.

For USB, use class `GET_REPORT` with `bmRequestType=0xA1`, `bRequest=0x01`,
`wValue=0x0301` (Feature, report ID 1), `wIndex` equal to the management
interface number and `wLength=64`. The host API may handle the report ID
prefix separately; normalize it exactly once. A failed, short or malformed
read MUST fail discovery, not return default information. The host MUST bound
the read with a finite implementation-specific deadline. Management MUST
reject `SET_REPORT` for this read-only report. Reads MAY occur while bus
channels are active and MUST NOT disrupt their operation.

## I²C channel pages

I²C channel `i` uses logical page `0x10 + i`. Open the HID interface
mapped to that page by the common Feature report. Send channel `INFO` (`0x01`) on
that interface to discover addressing modes, combined-transfer support,
speeds and maximum write/read lengths. The [shared INFO layout](#command-0x01-info)
defines the exact fields; the I²C-specific values are defined below. Send I²C transactions and read
all replies on the same interface.

| Application usage | Commands |
| --- | --- |
| `0x0010` | `0x01` INFO; `0x13` I2C_TRANSFER; `0x14` I2C_SYNC |

Use the [vendor-defined HID Usage Page](#hid-interface-reference).
Cache INFO for the session. A normal transaction needs only one transfer
request and one result. [SYNC](#i2c_sync-0x14) is for recovery, not setup
before every transfer. Former commands `0x10..0x12` are unassigned
(UNKNOWN_COMMAND); do not reinterpret older requests.

### I²C INFO capabilities

Feature bit 0 advertises ten-bit addressing and bit 1 combined write-read.
Other bits are reserved. `max_write` and `max_read` MUST be positive;
`max_exchange` and `cs_count` MUST be zero. There is no `cs_high` bitmap.
I²C write and read are mandatory. Combined transfers use the two
independent maxima, not their sum as a single limit.

#### Recommended I²C transaction limits

General-purpose channels SHOULD support these sizes in one transaction:

| INFO field | Recommended capacity | Example |
| --- | ---: | --- |
| `max_read` | 256 bytes | Read a 256-byte memory page |
| `max_write` | 258 bytes | Write a two-byte memory offset followed by 256 data bytes |

Channels MAY advertise smaller or larger limits within the
[binding limits](#fragment-layout). Hosts MUST use the actual INFO values,
not assume these recommendations. Register or memory offsets sent in `tx`
count toward `max_write`; the I²C target address and OHBP headers do not.
For example, a combined read using a two-byte offset needs `w=2`, `r=256`.

These are controller capacities, not guarantees about a target chip.
Applications must respect the target's page boundaries and write-cycle
timing. HID fragmentation does not insert a STOP or split a bus transaction.

#### Shared I²C payload buffer (non-normative)

Each independent channel can reuse one `max(max_write, max_read)` byte
buffer for both phases (258 bytes at the recommended capacities). Keep
the request fields and progress counters separate from the payload.

1. Start each transfer with zero valid receive bytes. A write-only transfer
   returns no data, not a buffer of zeros or an echo of `tx`.
2. Before a read, clear the entire receive area (`max_read` bytes) to zero.
   For write-read, wait until the write succeeds and the controller and DMA
   have released `tx`. Clear before reception starts, without inserting a
   STOP. Use separate storage if the driver cannot guarantee this ordering.
3. Fill the buffer from offset zero with actual bus data. Only a successful
   read of all `r` bytes makes them available as response data. Never use
   initialization zeros to complete a short read. Retain the result until
   the transport no longer needs it.

### I²C master

Send these commands and receive their results on the selected I²C channel
page. Offsets below are relative to the **request body**: they do not
include the [core header](#core-messages) or [HID framing](#fragment-layout).
Counts are unsigned 16-bit little-endian data-byte counts.

#### I2C_TRANSFER `0x13`

One request describes one complete transaction to a single target.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `speed` | Zero-based index into this channel's INFO speed list; not a frequency in Hz |
| 1 | 1 | `mode` | `0`: seven-bit address; `1`: ten-bit address |
| 2 | 2 | `address` | Unshifted target address, little-endian |
| 4 | 2 | `w` | Number of bytes to write |
| 6 | 2 | `r` | Number of bytes to read |
| 8 | `w` | `tx` | Write data in bus order; absent if `w=0` |

The request body is exactly `8 + w` bytes. Success returns exactly `r`
bytes in bus order (empty for a write). See [Results](#results) for failures.

| `w` | `r` | Operation | Bus sequence (`S` START, `Sr` repeated START, `P` STOP) |
| ---: | ---: | --- | --- |
| >0 | 0 | Write | S, address-write, w bytes, P |
| 0 | >0 | Read | S, address-read, r bytes, P |
| >0 | >0 | Write-read | S, address-write, w bytes, Sr, address-read, r bytes, P |
| 0 | 0 | INVALID | No bus activity; no address-only probes |

Write-read requires feature bit 1. If absent, return UNSUPPORTED; never
substitute two separate transactions.

For the [register-read example](#one-transaction),
assuming speed index 0 and seven-bit addressing, the request body is:

| Offset | Bytes | Meaning |
| ---: | --- | --- |
| 0 | `00` | Speed index 0 |
| 1 | `00` | Seven-bit addressing |
| 2 | `50 00` | Target address `0x50` |
| 4 | `01 00` | Write one byte |
| 6 | `02 00` | Read two bytes |
| 8 | `10` | Register byte to write |

The full report, including header, transaction ID and padding, is shown in
the [wire example](#read-register-0x10-on-i²c-0-address-0x50).

#### I²C bus rules

Mode 0 selects a seven-bit unshifted address `0x08..0x77` (reserved
ranges excluded); mode 1 selects
ten-bit `0..0x3ff` and requires feature bit 0. No R/W bit in the field.
Other modes are invalid. Require `w <= max_write` and `r <= max_read`.
Apply the selected configuration before START.
If the bus is not free at acquisition, return BUS_BUSY without generating
START or waiting for another master to finish. Observe the required bus-free
interval. Controllers MUST honour target clock stretching during transfer,
waiting for SCL to rise within the execution budget; an expired transfer
returns BUS_TIMEOUT.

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
it and avoid unsolicited clocks on shared buses. SYNC does not clear a stuck bus.

#### I2C_SYNC `0x14`

SYNC is a mandatory **per-interface ordering barrier**. Use it after an
uncertain exchange or unclean handoff on this I²C channel only. It never
accesses the peripheral, resets the adapter or changes another channel's
state, deadlines or ability to execute. It cannot establish whether a lost
transfer took effect.

| Body | Offset | Size | Value |
| --- | ---: | ---: | --- |
| Request | 0 | 8 | Fresh opaque token, never reused while an old reply could survive |
| OK response | 0 | 8 | Exact token echoed in the same byte order |

1. **Host:** Quarantine this interface and establish exclusive ownership.
   Stop normal submissions. Cancel and join old host I/O, ensuring no old
   OUT can arrive after SYNC and no prior reader can consume its reply.
   Verify the route, version and report sizes. If ordering or ownership
   cannot be guaranteed, remain quarantined.
2. **Host:** Start draining queued Input reports in order **before** sending
   SYNC. Keep reading concurrently while submitting SYNC with a new ID and
   token, even if OUT is blocked. Use ordinary framing and a finite overall
   deadline covering prior execution, draining and the entire handshake.
   After an unclean handoff SYNC MAY precede INFO using a local deadline.
3. **Device:** Finish or safely abort active work within its existing
   budget. Deliver all pending response fragments before accepting SYNC;
   normal OUT backpressure still applies. In Receive only, a valid first
   SYNC fragment (offset zero, valid request header, version, ID, length
   eight and padding) replaces an unfinished assembly on this interface
   without dispatching or replying to that assembly. Apply normal assembly
   and validation to SYNC, including duplicate-ID checks.
4. **Device:** Return OK only after all earlier work is quiescent and no
   old callback or report can follow the echo. If cleanup cannot guarantee
   this, return INTERNAL and inhibit transfers until safe. Record the SYNC
   ID normally. The physical bus may still be busy on the next transfer.
5. **Host:** Discard stale reports until a complete, valid OK response
   matches this interface, version, command, ID **and token**. Only then
   obtain fresh INFO and validate it before resuming transfers. No other
   response releases quarantine. On error, missing echo or deadline expiry,
   fail locally and keep the channel isolated. A new SYNC attempt uses a
   fresh ID and token; never replay the old transfer automatically.

For example, after losing the response to ID 5 on I²C 0, drain that
interface and send SYNC ID 6 with body `01 02 03 04 05 06 07 08`.
An old ID 5 result is not the barrier. After the matching echo, send INFO
ID 7. I²C 1 and SPI continue without rediscovery.

## SPI channel pages

SPI channel `i` uses logical page `0x30 + i`. Open the HID interface
mapped to that page by the common Feature report. Send channel `INFO` (`0x01`) on
that interface to discover supported modes, bit order, speeds, transfer
limit and per-select polarity. The [shared INFO layout](#command-0x01-info)
defines the exact fields; the SPI-specific values are defined below. Send SPI transactions and read
all replies on the same interface.

| Application usage | Commands |
| --- | --- |
| `0x0020` | `0x01` INFO; `0x20` exchange |

The application usage uses the [vendor-defined HID Usage Page](#hid-interface-reference).

### SPI INFO capabilities

Feature bit 0 advertises LSB first; bits 4, 5, 6 and 7 advertise modes 0,
1, 2 and 3, respectively. At least one mode MUST be advertised; other
feature bits are reserved. `max_exchange` and `cs_count` MUST be positive;
`max_write` and `max_read` MUST be zero. SPI exchange is mandatory.
SPI mode 0 is not implied; MSB first is always supported.

Bit `i % 8` of `cs_high[i / 8]` (integer division) is 1 for active-high
select `i`, 0 for active-low. Unused high bits MUST be zero.

### SPI master

Send the exchange request and receive its result on the selected SPI
channel page. Offsets are relative to the request body, excluding the core
header and HID framing.

#### SPI_EXCHANGE `0x20`

| Request body offset | Size | `0x20 SPI_EXCHANGE` field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `speed` | Index in this channel's `hz` list |
| 1 | 1 | `mode` | 0..3 |
| 2 | 1 | `flags` | Bit 0 LSB first, bit 1 expected active-high; bits 2..7 zero |
| 3 | 1 | `cs` | Zero-based chip-select index on this controller |
| 4 | 2 | `n` | Number of full-duplex byte pairs |
| 6 | `n` | `tx` | Bytes to transmit in order |

The request body is `6 + n` bytes. A successful response body contains
exactly `n` received bytes, one for each transmitted byte, in bus order.
The host provides any dummy bytes needed to clock a target's response.
See the [SPI wire example](#exchange-two-bytes-on-spi-1-cs-1).

#### SPI bus rules

Mode is `2*CPOL + CPHA` in `0..3` and MUST be advertised. CPOL sets idle
clock level; CPHA 0 samples on the leading edge, 1 on the trailing edge.

| Mode | CPOL | CPHA | Required INFO feature bit |
| ---: | ---: | ---: | ---: |
| 0 | 0 | 0 | 4 |
| 1 | 0 | 1 | 5 |
| 2 | 1 | 0 | 6 |
| 3 | 1 | 1 | 7 |

Flags bit 0 selects
LSB first instead of MSB first within each byte and requires feature bit 0.
`cs` is a logical index below `cs_count`; physical mapping is board-specific.
Flags bit 1 MUST equal the advertised `cs_high` bit for `cs`. It asserts
the host's expected polarity, never changes wiring or idle levels. Reject
a mismatch with UNSUPPORTED before touching any pins.

Require `1 <= n <= max_exchange`. Establish inactive select levels before
enabling outputs at startup and after reset. Keep all selects inactive
while configuring order, frequency and the idle clock level. Assert only
the requested select once, clock exactly
`8*n` cycles full duplex in byte order on success, then deassert. Return
one byte per transmitted byte. The host supplies any dummy bytes. Gaps
between bytes are allowed; no guaranteed cadence or select hold across
commands. On failure stop clocking and deassert before replying. A target
that does not drive valid data need not cause a detectable controller error.
Boards MUST document select setup, hold and minimum inactive timing, clock
tolerance and any inter-byte gap guarantees. The wire profile provides no
programmable delays. Hosts MUST NOT approximate a timing-sensitive sequence
by splitting it across commands.

## Wire examples
### One transaction

To read two bytes from register `0x10` of an I²C target at address `0x50`
on channel 0, the host does the following:

1. Open management page `0x00` and read Feature report `0x01`. Its map
   identifies the USB interface for I²C page `0x10`.
2. Open that interface and send channel `INFO` (`0x01`). Read its response
   on page `0x10`. Confirm combined write-read is supported and select a
   speed index advertised by this channel.
3. Send `I2C_TRANSFER` (`0x13`) on page `0x10`, specifying address
   `0x50`, one write byte `0x10` and a read length of two bytes.
4. Receive the result on **the same page `0x10`**. On success it contains
   exactly two bytes. On error, inspect the status instead.

The adapter performs one complete bus transaction:

```text
START → address 0x50 + write → 0x10 → repeated START
      → address 0x50 + read  → two bytes → STOP
```

The channel is selected by the interface; `0x50` selects the peripheral on
that bus. The host sends an Output report and receives an Input report on
the same interface. See the [complete encoded exchange](#read-register-0x10-on-i²c-0-address-0x50).


These examples use the routing table below and 64-byte reports.
`+ N zeros` means append exactly N zero bytes. The interface number
selects the handle and is **not** a byte in a channel report.

### Example routing table

Interface numbers are illustrative, not OHBP assignments. All rows use
Usage Page `0xFF00`.

| Logical page | USB interface | Application usage | `bus_type` | `channel_id` | Purpose |
| --- | --- | --- | --- | --- | --- |
| `0x00` | 0 | `0x0001` | - | - | Adapter management |
| `0x10` | 2 | `0x0010` | `0x01` | `0x00` | I²C 0 |
| `0x11` | 4 | `0x0010` | `0x01` | `0x01` | I²C 1 |
| `0x30` | 3 | `0x0020` | `0x02` | `0x00` | SPI 0 |
| `0x31` | 5 | `0x0020` | `0x02` | `0x01` | SPI 1 |

To access `0x50` on I²C 1 instead of I²C 0, send the request to interface
4 instead of 2. The address bytes stay `50 00`. To change from CS 0 to
CS 1 on SPI 1, keep interface 5 and change `cs` and, if needed, the
expected polarity flag.

### Discover the adapter and its pages

On the example adapter's management interface 0 (Usage Page `0xFF00`,
Application usage `0x0001`), read Feature report 1. The report describes
firmware 1.2.3, two I²C channels and two SPI
channels. Its table maps pages `10`, `11`, `30`, `31` to interface numbers
`02`, `04`, `03`, `05`, respectively. These are hexadecimal byte values.

```text
GET_REPORT Feature 01:
01 4f 48 42 50 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 02 03 02 02 10 02 11 04 30 03 31 05 + 28 zeros
```

For the channel examples below, vertical bars separate HID framing, the
core header and the body.

### Discover SPI 1

After resolving logical page `0x31` to interface 5, use that interface
(Usage Page `0xFF00`, Application `0x0020`) to send INFO with
transaction ID 1. The device returns the `spi-mixed-selects-discovery`
fixture. No peripheral clocks are generated.

```text
OUT 01 01 00 00 00 | 4f 48 42 50 00 00 00 01 01 00 00 00 00 00 | + 45 zeros
IN  02 01 00 00 00 | 4f 48 42 50 00 00 01 01 01 00 19 00 00 00 | 02 01 f4 01 e8 03 f1 00 00 00 00 00 20 00 02 02 40 42 0f 00 80 84 1e 00 02 + 20 zeros
```

Input bytes 19 and 20 are `02 01`: SPI, channel 1. Body offsets 14 and
15 advertise two speeds and two selects. Speed indices 0 and 1 mean
1 MHz and 2 MHz. The final body byte `02` means CS 0 is active-low and
CS 1 is active-high. Firmware is reported on management page `0x00`.

### Exchange two bytes on SPI 1, CS 1

Keep interface 5. Use transaction ID 2, speed index 1, mode 3, flags
`03` (LSB first, active-high), CS 1 and two data bytes. The response
contains `00 ef` in receive order.

```text
OUT 01 02 00 00 00 | 4f 48 42 50 00 00 00 20 02 00 08 00 00 00 | 01 03 03 01 02 00 9f 00 + 37 zeros
IN  02 02 00 00 00 | 4f 48 42 50 00 00 01 20 02 00 02 00 00 00 | 00 ef + 43 zeros
```

### Read register 0x10 on I²C 0, address 0x50

Use interface 2 after confirming combined support and speed index 0
(100 kHz). Transaction `0x1234` writes one register byte, issues a
repeated START and reads two bytes without releasing the bus.

```text
OUT 01 34 12 00 00 | 4f 48 42 50 00 00 00 13 34 12 09 00 00 00 | 00 00 50 00 01 00 02 00 10 + 36 zeros
IN  02 34 12 00 00 | 4f 48 42 50 00 00 01 13 34 12 02 00 00 00 | ab cd + 43 zeros
```

The controller generates address bytes `a0` and `a1` on the physical
bus. Neither replaces `50 00` in the request. For the same operation
fragmented into 19-byte reports, see the [worked example](../examples/README.md#read-two-bytes-from-an-i²c-register).


### Example: selecting an SPI speed

Suppose SPI 1 reports `speed_count=2` and its `hz` list contains:

| Index sent in a request | `hz` value from INFO | Nominal speed |
| ---: | --- | ---: |
| `0` | `40 42 0f 00` | 1,000,000 Hz |
| `1` | `80 84 1e 00` | 2,000,000 Hz |

To request 2 MHz, put `01` in the transfer's `speed` field. Do not put
the four-byte frequency there. The complete INFO response for this
example is shown in [Discover SPI 1](#discover-spi-1).

## HID interface reference

**Discover the adapter on logical page `0x00`, then open the HID interface
mapped to the desired bus page. Select the peripheral in the command
body.** No transfer contains a bus number. An OHBP logical page is not a
USB HID Usage Page, USB interface number, or HID report ID.

The [common](#common-page-0x00), [I²C](#i²c-channel-pages) and
[SPI](#spi-channel-pages) sections define their respective application
usages and access methods.
These assignments are required for this OHBP profile, not globally unique
USB assignments. Every adapter MUST expose exactly one management interface
and one interface for each bus channel. Each has one top-level Application
collection. Management is not a bus channel and MUST NOT access peripherals.
Other logical pages are reserved for future specification revisions; hosts
MUST NOT infer functionality from them. See [Extending OHBP](#extending-ohbp).

### Report ID allocation

| Interface | Report ID | Report usage | Type | Direction | Size including ID | Contents |
| --- | --- | --- | --- | --- | --- | --- |
| Each channel | `0x01` | `0x0002` | Output | Host to device, interrupt OUT | `R_out` | Request fragment |
| Each channel | `0x02` | `0x0003` | Input | Device to host, interrupt IN | `R_in` | Response fragment |

The [common page](#common-page-0x00) defines its Feature report.
All application and report usages are on HID Usage Page `0xFF00`; report ID `0x00` is
unused. Report IDs are scoped by interface and report type. The recommended
channel baseline is 64 bytes including the ID in each direction. Read the
actual sizes from the [report descriptor](#usb-hid-binding).

Every channel request and its response MUST use the same logical page and its mapped
HID interface: the host sends Output report `0x01` there and receives Input
report `0x02` there. All fragments remain on that interface. For example,
INFO, I²C read commands and their results for page `0x10` all use page
`0x10`; the host does not switch to management page `0x00` to read results.
The common Feature report is read directly from the management interface.

### Addressing a bus

The host route is **(physical adapter, logical page)**. The page sections
define the page numbers; the [common page](#common-feature-report-layout)
defines their mapping. The current USB binding permits at most **14 bus
channels total**: the management HID interface
requires an interrupt IN endpoint, and each channel requires an interrupt
IN and OUT endpoint. USB allows at most 15 nonzero endpoints per direction.
Management does not require an interrupt OUT endpoint. Hardware may support
fewer channels.

1. Enumerate candidate management HID interfaces using the [common page's
   usage](#common-page-0x00). Acquire the selected interface and determine
   its Feature report size. These values are shared with other products,
   including PicoUart, so validate the common report rather than assuming identity.
2. Read the [common Feature report](#common-feature-report-layout), validate
   the complete report and protocol version, and read its channel counts
   and page-to-USB interface table. The table, not a page number, identifies
   the USB interface.
3. Use a verified common USB parent to match the selected table entry to
   exactly one enumerated HID interface of the required usage and interface
   number. If parent or interface identity is unavailable or ambiguous,
   fail locally. An adapter ID alone is neither guaranteed unique nor
   sufficient to establish USB parentage.
4. Open that interface, establish ownership and report sizes, and send
   [INFO](#command-0x01-info). Verify its bus type and channel ID against
   the selected page and mapping. Reject mismatches before bus access.
5. Use the matching handle for every fragment of the transfer and its
   reply. Choose a speed index from **that channel's** INFO. Put the
   unshifted I²C address at request body offset 2 or the SPI chip-select
   index at offset 3. Neither is a controller number.

See the [wire examples](#wire-examples) for a concrete
mapping and bus operations.

## Core messages

An OHBP **channel** is one independently addressable controller with its
own discovery data, request state and deadlines. The transport selects the
channel; a target address or chip select does not create another channel.
These core messages, transaction IDs and state machine apply only to bus
channel interfaces. The management Feature report does not use them.

A message consists of this fixed header and exactly `length` body octets.
The binding supplies the message boundary. Offsets are from the first octet.

| Offset | Type | Field | Meaning |
| --- | --- | --- | --- |
| 0 | bytes[4] | magic | ASCII `OHBP` (`4f 48 42 50`) |
| 4 | u8 | major | 0 in the current design profile; release-assigned otherwise |
| 5 | u8 | minor | 0 in the current design profile; release-assigned otherwise |
| 6 | u8 | kind | 0 request, 1 response |
| 7 | u8 | command | [Command](#commands-and-discovery); echoed even on error |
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
and transaction ID. The interface and ID together identify a transaction
within the current exchange. A VERSION response MUST
use the device's supported major/minor version while echoing the command and
ID. Hosts MUST accept a response with a different version only when its
status is VERSION; they MUST reject other mismatched responses.

The current protocol design uses major/minor `(0,0)`. This fixed value
identifies the unversioned design profile, not a `0.0.0` release or a
revision of this document. It cannot distinguish incompatible design edits.
The host reads the common Feature report first. Its version identifies the
device's highest supported protocol version. For `(0,0)`, the host MUST
support exactly that profile. A channel request with an unsupported version
gets VERSION in the device's supported envelope, echoing command and ID.
Hosts MUST stop on VERSION or a mismatched response; do not guess a layout.

For released versions, a new minor adds compatible functionality. Devices
MUST implement every earlier minor of that major, including the exact old
layouts, limits on feature bits and error meanings. For a released version,
the host MUST select its highest supported minor no greater than the
advertised minor of the same major, or fail before opening a channel if no
such profile exists. Use that selected version in channel INFO and all
subsequent requests. Never negotiate on a bus operation. The common Feature
report layout and reserved-zero rules remain unchanged within a major
version. Incompatible changes require a new major; protocol release patch
numbers do not affect wire behaviour.

### Commands and discovery

Channel INFO is defined below; bus command layouts and success responses
are owned by the [I²C](#i²c-master) and [SPI](#spi-master)
pages. See [Results](#results) for errors.

### Command 0x01 INFO

INFO is mandatory on each bus page and returns the channel type, index,
capabilities and all speeds in one exchange. Its request body is empty.
No peripheral access or separate configuration request is needed.
Offsets below are relative to the response body:

| Offset | Type | Field and meaning |
| --- | --- | --- |
| 0 | u8 | `bus_type`: `0x01` I²C, `0x02` SPI, not a bitmask |
| 1 | u8 | `channel_id`: stable within a bus family on this adapter |
| 2 | u16 | `fragment_ms`: nonzero inter-fragment deadline |
| 4 | u16 | `operation_ms`: nonzero execution budget including cleanup |
| 6 | u16 | `features`: family-specific bits |
| 8 | u16 | `max_write` |
| 10 | u16 | `max_read` |
| 12 | u16 | `max_exchange` |
| 14 | u8 | `speed_count`: 1..255 |
| 15 | u8 | `cs_count`: number of chip selects |
| 16 | u32[speed_count] | `hz`: ascending nominal clock rates |
| 16 + 4 * speed_count | bytes[ceil(cs_count/8)] | `cs_high`: fixed active-high select bitmap |

Require exactly `16 + 4*speed_count + ceil(cs_count/8)` body bytes
(maximum 1068). A device MAY generate this table incrementally. Channel
IDs MUST be dense per family as specified by the [common page](#common-feature-report-layout);
they do not equal USB interface numbers by implication. Adapter-wide ID
and firmware version are reported only by the common Feature report.

Discovery data MUST remain constant for a given profile until reset or
disconnect. Hosts SHOULD cache validated INFO for the open channel session.
Rates MUST be positive and strictly increasing. Each transfer selects a
zero-based index below `speed_count`. Never substitute another setting.
Actual clock tolerance is implementation-specific and MUST be documented.
All advertised combinations MUST work within the stated limits, subject to
runtime errors.

The [I²C](#i²c-info-capabilities) and
[SPI](#spi-info-capabilities) pages define family-specific feature
bits and valid limit fields. Limits exclude command fields. Each maximum
MUST fit the binding in both directions, including the longest enabled
prefix. Hosts MUST reject inconsistent discovery data and MUST NOT split
an oversized bus operation into smaller transactions.

### Results

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire operation completed; exact success body required |
| `0x01 MALFORMED` | Invalid envelope, reserved bits, length or fragment sequence |
| `0x02 VERSION` | Incompatible protocol version |
| `0x03 UNKNOWN_COMMAND` | Unassigned command |
| `0x04 UNSUPPORTED` | Absent bus, optional feature, mode or speed setting |
| `0x05 INVALID` | Invalid enum, address, select or count combination |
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
are protocol failures, never success. Hosts MUST reject impossible results
(for example DATA_NACK on SPI, unequal SPI counts or received bytes on a
write). Unknown counts apply only to directions used by the operation.

After the binding's discard, framing and immediate size rules, validate in
this order, stopping at the first failure:

1. Envelope (request status and reserved byte zero), then protocol version.
2. Immediate duplicate ID, then command assignment, then interface type.
   A known command for a different interface or family returns UNSUPPORTED.
3. Exact body shape including embedded lengths, then reserved bits
   (MALFORMED). An unknown command has no assumed body layout.
4. Enum ranges, address, select and counts (both I²C lengths zero or
   SPI length zero are INVALID), then
   advertised modes, addressing features, flags, polarity and speed index
   (UNSUPPORTED), then data maxima (LIMIT).
5. Controller availability (BUS_BUSY), then execute once. Only execution
   can produce bus progress. Report the first bus failure; if cleanup
   cannot establish a safe controller state, return INTERNAL and inhibit
   further transfers until safe or reset.

## USB HID binding

The descriptor MUST use the [HID interface assignments](#hid-interface-reference)
and [report IDs and usages](#report-id-allocation) above, with exactly
one top-level Application collection per interface.
Hosts MUST verify that descriptor usage, page mapping and INFO bus type agree; descriptor
values do not authenticate a device. Hosts SHOULD require user selection or
trusted configuration before bus access and MUST not identify OHBP devices
by VID/PID alone. Implementers must use USB identifiers they are entitled to
use.

Management and each channel map to separate HID interfaces with distinct
interface numbers, even for controllers of the same family. Management
MUST have a distinct interrupt IN endpoint as required for a HID interface,
but has no Input or Output reports and requires no interrupt OUT endpoint.
It returns the Feature report over the default control endpoint, not over
interrupt IN; if the host polls its interrupt IN endpoint, it MUST NAK.
Each channel MUST have its own interrupt OUT and IN endpoints. Endpoint
addresses MUST be unique in the active configuration; OUT and IN may use
the same endpoint number. USB interface numbers, paths, VID/PID and strings
are transport metadata, not channel IDs.
Each channel interface has numbered interrupt Output reports (host to device,
ID 1) and interrupt Input reports (device to host, ID 2). Each direction has
one fixed size from that interface's descriptor; the two sizes MAY differ.
No channel Feature report or control-only fallback is required by this profile.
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
instead of `09 10`. The management report descriptor is:

```text
06 00 ff 09 01 a1 01
15 00 26 ff 00 75 08
85 01 09 04 95 3f b1 02
c0
```

It declares Feature report ID 1, usage `0x04`, with 63 data bytes. The
separate USB interface descriptor declares the management interrupt IN
endpoint; the Feature report itself uses control `GET_REPORT`.

Baseline recommendation: `R_out=R_in=64`, one report per 64-byte
full-speed interrupt packet with suitable endpoints. This is **not**
a universal HID limit. Use the actual Report Count (wider item if needed)
and endpoint configuration. Each direction permits `19 <= R <= 65535`
subject to USB speed, stack and host limits. Larger reports may require
multiple packets; verify them separately. Never derive report size from
packet size.

Hosts MUST establish the management usage and Feature report size before
reading it. Before submitting channel INFO, establish the channel usage,
both report sizes, correct interface routing and ownership. If the backend
cannot do so or cannot deliver the required reports, fail locally rather
than guessing sizes or silently changing transfer paths.

### First report byte map

Offsets here count the report ID as byte 0. The map applies to the first
report in either direction. All multibyte numbers are little-endian.

| Report offset | Size | Field | Value |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | `01` request, `02` response |
| 1 | 2 | Fragment transaction ID | Same as at offset 13 |
| 3 | 2 | Fragment offset | `00 00` for the first report |
| 5 | 4 | Magic | `4f 48 42 50` |
| 9 | 2 | Protocol major, minor | One byte each, currently `00 00` |
| 11 | 1 | Kind | `00` request, `01` response |
| 12 | 1 | [Command](#commands-and-discovery) | Echoed in response |
| 13 | 2 | Core transaction ID | Nonzero |
| 15 | 2 | Body length | Entire body, excluding padding |
| 17 | 1 | [Status](#results) | Zero in requests |
| 18 | 1 | Reserved | Zero |
| 19 | variable | Body prefix | As much as fits; zero-pad unused space |

At report size 19 the first report carries no body. In a continuation,
only bytes 0..4 repeat as framing; byte 5 resumes the core message at
the specified [fragment offset](#fragment-layout), not a new header.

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
65535, so maxima for I²C writes (including combined), reads and SPI are
respectively 65513, 65521 and 65515 data bytes before device limits.
For each report take `min(C,T-offset)` bytes, then require all remaining
bytes zero. Next offset is previous offset plus bytes taken. End exactly
at T; no terminator, no packing two messages, no empty final fragment.
At baseline C is 59. Padding is not part of the core body.

**Efficiency guidance (non-normative).** A body of `B` bytes takes
`ceil((14+B)/(R-5))` reports in its direction. At 64 bytes, one Output
holds 37 I²C write bytes or 39 SPI bytes; one Input holds
45 read bytes. A one-speed INFO body is 20 bytes for I²C or 21 for SPI
with up to eight selects. Both fit in one Input. Use one combined command
for a register read and one full-duplex exchange for command, dummy clocks
and data under one select. Send successive fragments without per-fragment
acknowledgements; a successful transfer has only one OHBP result.
Queue USB I/O independently of controller work. Measure round-trip latency
and sustained payload rate separately from the nominal peripheral clock.

Require the exact report size for this interface and direction, correct
report direction, matching nonzero outer and inner IDs, contiguous offsets
strictly below T and unchanged ID throughout.
Discard wrong-size and wrong-report-ID reports before inspecting offsets.
When idle, discard nonzero offsets and first reports without a valid magic,
expected direction and matching nonzero inner and outer IDs. During assembly,
except for the [I²C SYNC restart](#i2c_sync-0x14), a conflicting offset or ID
aborts that assembly: discard the offending report, return MALFORMED for
the original identifiable request or fail the host exchange. For bad
padding return MALFORMED on a correlatable request or fail the host
exchange on a response. Never dispatch an incomplete
request. Hosts MUST also match response command, version and transaction
ID before accepting a result.

Devices MUST bound storage before copying a body. If T exceeds the binding
limit, respond immediately with LIMIT for a request or fail locally for
a response. For an otherwise well-framed request
too large to store, consume and validate the remaining slices without
buffering their data, then return the applicable command or size error.
No allocation proportional to an unchecked length is required.

### Per-interface state machine

This state machine applies to each bus channel, not the management Feature
report.

| State | Event | Required action and next state |
| --- | --- | --- |
| Idle | Valid first slice | Start assembly; go directly to Validate if complete, otherwise Receive |
| Receive | Next valid slice | Advance offset; remain in Receive or enter Validate at T |
| Receive | Valid first I²C SYNC slice on I²C, before conflict handling | Replace partial assembly; Validate if complete, otherwise Receive |
| Receive | Conflict, bad padding or gap expiry | Clear assembly; Respond with the framing error for the original identifiable request, otherwise return to Idle |
| Validate | Complete message | Apply validation order; Respond on error, INFO or completed I²C SYNC barrier, otherwise enter Execute for transfers |
| Execute | Completion, failure or execution deadline | Finish or abort, clean up, then Respond once |
| Respond | Final Input delivered to the USB host | Release response state and return to Idle |
| Any | USB reset or disconnect | Invalidate pending work and reports; apply reset rules below |

Discard rules above leave the state unchanged unless an abort is specified.
An identifiable bad first slice requiring an error enters Respond directly.
During Validate, Execute and Respond the device MUST backpressure further
OUT traffic on that channel (for example, leave OUT unarmed) and MUST NOT
replace the current result, queue another command or dispatch it in parallel.
An already buffered unsolicited extra report in these states MUST be
discarded. Hold a pending response until delivered or reset; do not abandon
it on an execution timeout. Other interfaces MUST remain serviceable.

### Ownership, timing and recovery

* One host owner and one outstanding normal request per bus channel. Hosts
  MUST serialize requests through the last response fragment on that
  interface, except for [I²C recovery](#i2c_sync-0x14).
  Use exclusive open or a shared lock/broker; if ownership cannot be
  established, fail locally. HID alone does not isolate processes.
  Concurrent uncoordinated use of one interface is unsupported.
* Controller interfaces MUST maintain separate request
  assembly, response state, transaction-ID history and deadlines. A device
  MUST permit simultaneous bus execution on independent controllers; it
  MUST NOT serialize their bus-active intervals solely because of OHBP.
  USB packets and response fragments may be interleaved across interfaces.
  Expose one channel per independent physical bus, not aliases for the
  same wires. Sharing CPU, memory or DMA is permitted if scheduling meets
  all advertised deadlines under concurrent load. For mutually exclusive
  pin mappings expose only the active configuration until re-enumeration.
  No synchronized starts, cross-channel ordering or atomicity are promised.
  Multiple I²C target addresses or SPI chip selects on one controller use
  that same interface and are serialized; OHBP does not promise concurrent
  transactions on one controller.
* Choose a nonzero initial ID per interface, then increment for each new
  request on that interface, wrapping `65535` to 1. A device retains the
  most recent completed core request ID per interface, including command
  errors, until replaced or reset. Record it on entry to Respond after
  envelope and version checks pass, not for framing failures or VERSION.
  Reject immediate reuse with DUPLICATE
  regardless of payload; do not replay cached data. This is not general
  deduplication. Hosts MUST NOT retransmit an uncertain transfer. On an
  initial discovery-command collision use a fresh ID on that interface.
* `fragment_ms` is the maximum gap between consecutive fragments of one
  message, measured by the receiver from each accepted non-final report.
  At or beyond expiry discard partial state before processing more input;
  unrelated traffic never extends the deadline. The device sends
  FRAGMENT_TIMEOUT for an identifiable partial request. Hosts fail locally
  on incomplete responses. `operation_ms` bounds execution from complete
  request receipt to result ready, including validation and cleanup.
  Reserve worst-case abort and cleanup time **inside** this budget; stop
  stalled work early enough to return BUS_TIMEOUT within it. Device limits MUST
  account for the slowest supported maximum transfer. USB delivery and
  host scheduling are extra; hosts SHOULD allow documented margin and
  MUST bound waits. Initial channel INFO uses a finite implementation-specific
  host deadline covering the entire response, including all fragments,
  because the limits are not yet known. Apply advertised limits only after
  validating that interface's discovery response. For subsequent exchanges budget request delivery,
  `operation_ms` and response delivery separately; never use the fragment
  gap as the deadline for the first result.
* Timeout, disconnect, reset or invalid reply after submission means
  **completion unknown** unless a definitive result was received. USB
  cancellation does not undo a bus action. Surface this separately from
  a reported bus timeout. A valid final error completes the exchange; it
  does not necessarily establish the peripheral's state.
* After uncertain completion or an unclean ownership handoff, quarantine
  the affected interface. Closing a handle, waiting, changing ID or sending
  INFO is **not** a synchronization barrier. For I²C use
  [I2C_SYNC](#i2c_sync-0x14); a failed handshake MUST NOT trigger an
  automatic adapter reset. For SPI, or as a last resort for I²C, stop
  submissions, cancel and drain old host I/O, discard queued reports and
  require a confirmed USB device reset or physical disconnect and fresh
  enumeration before reuse. A reset affects **all** interfaces: coordinate
  with their owners first; fail locally if a safe reset cannot be established.
  Treat unresolved operations on every affected channel as unknown.
* On USB reset or disconnect, the adapter MUST invalidate all assemblies,
  ID history, queued responses and late driver completions. Abort active
  work safely, release bus resources and restore inactive selects before
  accepting new requests. Start idle; never resume an interrupted transfer.
  The host MUST reacquire ownership, verify identity, read a fresh common
  Feature report and channel INFO, and
  invalidate all old configuration before further transfers. This barrier
  does not undo peripheral effects or authorize replay.


## Extending OHBP

Command allocation is global: `0x01..0x0f` for discovery and management,
`0x10..0x1f` for I²C, `0x20..0x2f` for SPI, `0x30..0xef` for future
assignments. `0x00` and `0xf0..0xff` are reserved. Every unassigned command
returns UNKNOWN_COMMAND; a range is not permission for private reuse.

For a new family, propose a specification change before shipping a binding:

1. Assign a bus type, logical page range or an explicit extended-page
   scheme, Application usage and commands. `0x10..0x1F` and `0x30..0x3F`
   each reserve 16 logical positions. Exceeding either range or the current
   14-channel USB endpoint limit requires an explicit future revision,
   not overflow into a reserved page. Extend the common Feature report and
   its version rules before advertising any additional page. Retain the shared
   Usage Page, envelope, channel ownership, correlation and framing. Do not
   identify a family by interface number or repurpose existing feature bits.
2. Define the smallest complete operation with observable start and end
   conditions. For example, a proposed 1-Wire operation could encompass
   reset, presence detection and data slots, not one USB request per edge.
   Keep timing-critical work on the controller.
3. Specify a bounded INFO layout, mandatory baseline, optional features,
   units, limits and invalid combinations. Do not invent chip selects or
   clock indices for a family that has neither. Define how older profiles
   see the channel; unknown usages MUST NOT be opened as I²C or SPI.
4. Specify electrical idle levels, ownership, timeouts, abort, partial
   effects, reset and any explicit user authorization. If a family requires
   persistent state, unsolicited events or streaming, define that lifecycle
   in a separate reviewed profile rather than weakening single-request rules.
5. Supply byte-exact discovery, success, boundary and rejection vectors,
   expected bus traces and recovery tests. Demonstrate that existing
   channels and older profiles retain their behaviour.

## Host library API profiles

The [host API profile](host-api.md) describes Python `smbus2`/`spidev`,
Rust-native and .NET `System.Device` mappings. Libraries MUST reject
unsupported operations explicitly rather than change bus effects. API
compatibility and wire conformance require separate evidence.

## Open design questions

Non-normative; changes need review and new vectors before adoption.

* How should independent vendors avoid usage collisions and identify
  adapters without exposing persistent tracking IDs?
* Which platform-specific parent identifiers reliably group interfaces
  when adapter IDs are unavailable or duplicated?
* Which report sizes and interrupt OUT paths work across actual host
  backends? Is a SET_REPORT fallback needed?
* Which host backends can guarantee ordered draining and cancellation for
  I²C SYNC across an unclean ownership handoff?
* Which additional timing guarantees merit portable discovery fields?

## Specification and ownership

This document is the normative OHBP specification. Keep each rule in its
owning section; summaries and examples do not override normative text.

| Section | Owns |
| --- | --- |
| [Common page](#common-page-0x00) | Management Feature report, identity and page-to-interface mapping |
| [I²C pages](#i²c-channel-pages) | I²C command layouts, capability bits and bus semantics |
| [SPI pages](#spi-channel-pages) | SPI command layouts, capability bits and bus semantics |
| [Shared transport and channel INFO](#hid-interface-reference) | Shared INFO fields, message envelope, HID binding, status, timing and recovery |
| [Reading the contract](#reading-the-contract) and [Extending OHBP](#extending-ohbp) | Normative terminology and extension principles |

The [additional examples](../examples/README.md) are non-normative.
[Conformance fixtures](../tests/conformance/README.md) capture golden cases
and expected outcomes; the [host API profile](host-api.md) describes planned
language API mappings. None defines the wire.

When a rule changes, edit its owning section first. Update another section
or document only when its own contract, link, example, fixture or test is
affected. Do not copy field layouts or normative rules into summaries. Wire
changes still require matching peers and independently reviewed conformance
vectors; see [Project status](../docs/status.md).
