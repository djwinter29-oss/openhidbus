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
5. [I²C channels](#i²c-channels)
6. [SPI channels](#spi-channels)
7. [Channel model](#channel-model)
8. [Transactions and recovery](#transactions-and-recovery)
9. [USB HID binding](#usb-hid-binding)
10. [Security considerations](#security-considerations)
11. [Conformance coverage](#conformance-coverage)
12. [Extending OHBP](#extending-ohbp) and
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
  requests as Output and responses as Input reports. The I²C target
  address or SPI chip select travels inside the request.
* A request is one complete I²C transaction, with at most one write and
  one read phase, or one SPI exchange framed by one chip select. It fits
  one report and so does its response.
* Each channel handles one request at a time; independent channels run
  concurrently.

For example, to use I²C channel 1 the host reads its INFO as Feature
`0x22`, writes requests as Output `0x23` and reads responses as Input
`0x23`:

```text
Host                                   Device
 |-- GET_REPORT Feature 0x22 ---------->|   INFO (control endpoint)
 |<------------------ INFO 0x22 --------|
 |-- Output 0x23: I2C_TRANSFER -------->|   request (interrupt OUT)
 |<------------ Input 0x23: response ---|   response (interrupt IN)
```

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
peripheral on the bus. `R` is the size of every data report, Output and
Input, including the report ID; see [report sizes](#report-sizes).

## Report ID allocation

| Report ID | Name | Type | Direction / access | Size including ID | Purpose |
| --- | --- | --- | --- | --- | --- |
| `0x00` | None | None | None | None | Unused; every OHBP report is numbered |
| `0x01` | [Device Identity report](#device-identity-report-0x01) | Feature | Device to host, control endpoint; read-only | 64 bytes | Protocol version, adapter identity, firmware and channel counts |
| `0x20 + 2i` | [I²C INFO](#i²c-info-capabilities) | Feature | Control endpoint; read, and write for the [clock setting](#i²c-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of I²C channel `i` |
| `0x21 + 2i` | [I²C data](#i²c-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R` | One complete request (Output) or response (Input) for I²C channel `i`; one HID report |
| `0x40 + 2i` | [SPI INFO](#spi-info-capabilities) | Feature | Control endpoint; read, and write for the [clock ceiling](#spi-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of SPI channel `i` |
| `0x41 + 2i` | [SPI data](#spi-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R` | One complete request (Output) or response (Input) for SPI channel `i`; one HID report |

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
* Feature reports have 63 data bytes after the ID; data-report sizes are
  set in [Report sizes](#report-sizes).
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
* **Request shape.** A device answers a `GET_REPORT(Feature)` with
  `wLength` of 64 or more with exactly 64 bytes. Because 64 is a
  multiple of every permitted `bMaxPacketSize0`, the last data packet is
  full-size: with `wLength` 64 the data stage ends there, and with a
  larger `wLength` the device MUST end it with a zero-length packet
  (USB 2.0 §5.5.3). It stalls, without any other effect:
  * a `GET_REPORT(Feature)` with `wLength` below 64;
  * a `SET_REPORT(Feature)` with `wLength` other than 64;
  * a Feature request whose report ID is not a Feature report in the
    [allocation](#report-id-allocation) for an advertised channel,
    including a data report ID such as `0x21` or `0x41`;
  * a `SET_REPORT(Feature)` whose report byte 0, the report ID, differs
    from the low byte of `wValue`.
* **Reads.** A device MUST answer a read at any time, including while
  channels execute. A read MUST NOT touch any bus, consume a pending
  response, affect ID history, extend a deadline or wait for a
  transaction. It is a snapshot, not a recovery barrier.
* **Timing.** A device MUST answer or stall every Feature request
  without waiting for a transaction, reset work or Input delivery on any
  channel. It SHOULD meet the USB 2.0 §9.2.6.4 limits for standard
  requests. Reset work continues after acceptance.
* **Writes.** Only channel Feature reports accept writes; see
  [channel Feature writes](#channel-feature-writes), subject to the
  request shape above. The device rejects a write by stalling the control request,
  which changes nothing and does not say why. There is no response
  report.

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
| 12 | 1 | `protocol_major` | Highest supported protocol major |
| 13 | 1 | `protocol_minor` | Highest supported protocol minor |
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
representing the highest supported protocol version, for example
`00 01` for OHBP 0.1; see [protocol versions](#protocol-versions). This
report's layout is fixed for a protocol major version.

**`firmware_major`**, **`firmware_minor`** and **`firmware_patch`** are
separate octets: `01 02 03` denotes 1.2.3, while `00 00 00` means
unavailable. Together they are diagnostic only, never a compatibility or
feature test.

**`mcu_name`** and **`board_name`** are free text supplied by the
firmware, for example `RP2040` and `Pico`.

* Printable ASCII (`0x20..0x7E`), terminated by NUL (`0x00`) and
  zero-padded to 16 bytes. A 16-character value has no terminator. All
  zero means unavailable.
* They are informational only. OHBP assigns no values, and hosts MUST NOT
  use them to select features, behaviour or compatibility; capabilities
  come only from channel INFO.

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
| 8 | 2 | `reserved` | Zero |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 1 | `reset_epoch` | Count of completed [channel resets](#channel-reset), modulo 256 |
| 12 | 4 | `clock_hz` | Current nominal clock in Hz, 1..1000000; [writable](#i²c-channel-configuration) |
| 16 | 1 | `std_clocks` | Standard clocks the channel always accepts |
| 17 | 1 | `topology` | 1: single master; other values reserved |
| 18 | 2 | `stretch_ms` | Clock-stretch limit in milliseconds; 0 means none |
| 20 | 4 | `reserved` | Zero |
| 24 | 8 | diagnostics | [Channel diagnostics](#channel-diagnostics) counters |
| 32 | 31 | `reserved` | Zero |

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

**`max_write`** and **`max_read`** fit one data report; see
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

**`topology`** MUST be 1. It exists only to reserve 0 for a later
multi-master profile: the adapter is configured as the only master,
by the integrator of a fixed board or as the documented default of a
general-purpose adapter whose user owns the wiring. The adapter cannot
verify this; a wrong claim surfaces as ARBITRATION_LOST or BUS_BUSY.
Value 0 is set aside for a shared or unknown bus, which this profile
does not serve: a device MUST NOT expose such a bus as a channel.

**`stretch_ms`**, if nonzero, is the per-stretch timeout in
milliseconds. Before the [abort cutoff](#deadlines), the device does not
abort a target's continuous stretch of at most `stretch_ms`, and it
aborts one longer than `stretch_ms` plus a tolerance of
`1 + stretch_ms / 8` milliseconds (integer division) with BUS_TIMEOUT.
The tolerance absorbs timer granularity; see the
[design rationale](../docs/design-rationale.md#clock-stretch-tolerance).
[Clock-stretch timing](openhidbus-device.md#clock-stretch-timing) defines when a stretch
period starts and ends.

* The abort cutoff always takes precedence: it can end a stretch shorter
  than `stretch_ms` with BUS_TIMEOUT. `stretch_ms` is a timeout for one
  stretch, not a promise that the transaction tolerates it.
* `stretch_ms` MUST NOT exceed `operation_ms`. A device advertising a
  nonzero value SHOULD size `operation_ms` so that one full stretch of
  `stretch_ms`, the nominal maximum transfer and cleanup fit before the
  cutoff.
* Zero means the device does not time stretching; only the abort cutoff
  bounds it.

**Validity.** I²C INFO that violates any constraint in this section,
its [transaction limits](#i²c-transaction-limits) and
[execution budget](#execution-budget), or the
[shared discovery rules](#discovery-rules-for-both-families) is invalid.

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

### I²C data report

Requests (Output) and responses (Input) use this layout and the
[shared data-report rules](#data-reports):

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | [Transaction ID](#transaction-ids): `seq` then `epoch`; echoed in the response |
| 2 | 1 | `cmd` | Request: `0x20` I2C_TRANSFER. Response: result status, `0x00` OK |
| 3 | 2 | `address` | [Target address](#target-address); echoed in the response |
| 5 | 2 | `write_count` | Request: payload bytes to write. Response: payload bytes written |
| 7 | 2 | `read_count` | Request: bytes to read. Response: bytes read |
| 9 | `R - 10` | `data` | Request: payload bytes to write. Response: bytes read. Then zero padding |

**`write_count`** and **`read_count`** in a request give the number of
payload bytes in `data` and the length of the read phase; neither counts
the address. In a response they carry the [progress](#progress-counts).

**`data`** in a request holds exactly `write_count` payload bytes, written
on the bus in order after the address. In an OK response it holds exactly
`read_count` bytes received in bus order; in an error response it is
empty.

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
| 6 | Nonzero reserved `address` bits 10..14, `write_count` larger than `data`, or nonzero padding | MALFORMED |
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

A transaction travels in one Output report and its result in one Input
report. `data` holds `R - 10` bytes, so `max_write` and `max_read` MUST
NOT exceed `R - 10`.

Channels SHOULD advertise those values unless the controller is smaller.

| Report size | Largest `max_write` | Largest `max_read` | Example |
| ---: | ---: | ---: | --- |
| 64 (baseline) | 54 | 54 | Read a 32-byte EEPROM page with a two-byte offset |
| 300 | 290 | 290 | Write a two-byte offset followed by a 256-byte page |

* Register or memory offsets sent in `data` count toward `max_write`; the
  `address` field and the other fixed fields do not. For example, a
  combined read using a two-byte offset needs `w=2`, `r=32`.
* These are controller capacities, not guarantees about a target chip.
  Applications must respect the target's page boundaries and write-cycle
  timing.

#### Execution budget

Devices and hosts MUST reject an impossible execution budget. At the
current `clock_hz`, every supported maximum transfer MUST satisfy:

```text
operation_ms * clock_hz >= 1000 * (9 * (w + r + address_bytes) + conditions)
```

* Use at least 64-bit arithmetic.
* Check the write and read maxima separately, and both together if
  write-read is advertised.
* `address_bytes` is one per phase for seven-bit addressing. For ten-bit
  addressing it is two for a write or probe, and three for a read or
  write-read.
* `conditions` counts a nominal budgeting allowance of one clock period
  for each START, repeated START and STOP (2 for a write, read or probe,
  plus 1 for each repeated START, so 3 for a write-read or a ten-bit
  read). These allowances are budgeting conventions, not exact physical
  timings.
* A device and host MUST evaluate the ten-bit values whenever feature
  bit 0 is advertised, because every advertised addressing mode MUST
  fit within the same channel-wide `operation_ms`. Otherwise evaluate the
  seven-bit values.
* A device MUST reject a clock write that would break this inequality.
* This nominal clocking minimum is necessary but not sufficient. It
  excludes clock stretching, which `stretch_ms` and the cutoff govern.
  Firmware MUST also allow for clock tolerance, bus timing, scheduling and
  safe cleanup within the [execution deadline](#deadlines).
* The formula is a consistency check on INFO; conformance is the
  measured [deadline](#deadlines).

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
| 8 | 2 | `reserved` | Zero |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 1 | `reset_epoch` | Count of completed [channel resets](#channel-reset), modulo 256 |
| 12 | 4 | `clock_hz` | Committed nominal SCK rate in Hz; [writable](#spi-channel-configuration) as a ceiling |
| 16 | 4 | `min_hz` | Lowest committable nominal SCK rate in Hz, defined below |
| 20 | 4 | `max_hz` | Highest committable nominal SCK rate in Hz, defined below |
| 24 | 8 | diagnostics | [Channel diagnostics](#channel-diagnostics) counters |
| 32 | 31 | `reserved` | Zero |

`controller_state`, `operation_ms`, `reset`, `reset_epoch`, `clock_hz`
and the diagnostics have the same offsets as in I²C INFO.

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | LSB first |
| 1..3 | Reserved, zero |
| 4, 5, 6, 7 | SPI modes 0 (CPOL 0, CPHA 0), 1 (0, 1), 2 (1, 0) and 3 (1, 1) respectively |

At least one mode MUST be advertised. Mode 0 is not implied; MSB first is
always supported.

**Committable rates** are the nominal rates this channel can produce
that also satisfy its [execution budget](#spi-payload-sizing).
**`min_hz`** and **`max_hz`** are their inclusive bounds; rates between
them need not all be committable. A channel MUST satisfy
`0 < min_hz <= clock_hz <= max_hz`. OHBP sets no upper limit on SCK:
`max_hz` is the adapter's hardware and wiring limit, not a target
capability guarantee.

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
| 0 | 2 | `id` | [Transaction ID](#transaction-ids): `seq` then `epoch`; echoed in the response |
| 2 | 1 | `cmd` | Request: `0x40` SPI_EXCHANGE. Response: result status, `0x00` OK |
| 3 | 1 | `flags` | Mode, bit order, expected select polarity and data directions; echoed |
| 4 | 1 | `cs` | Chip-select index; echoed |
| 5 | 2 | `count` | Request: bytes to clock. Response: bytes clocked |
| 7 | `R - 8` | `data` | Request: the [payload](#spi-payload) set by TX. Response: received bytes. Then zero padding |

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

The request payload, after which [padding](#data-reports) starts,
depends only on TX (`flags` bit 4), never on RX or `count`'s validity:

* **TX set:** exactly `count` bytes to transmit.
* **TX clear:** exactly one fill byte of any value `0x00..0xff`, also
  when RX is clear or `count` is zero. The device MUST NOT use any byte
  after the fill byte.

The response `data` holds exactly `count` received bytes in bus order,
one per clocked byte, in an OK response with RX set, whether read-only
or full duplex. It is empty in an OK response without RX and in every
error response, whatever the directions.

### SPI_EXCHANGE `0x40`

One request is one complete exchange: assert select `cs`, clock `8*n`
cycles full duplex, then deassert. Received byte `k` is the byte sampled
while transmit byte `k`, or the fill byte, was shifted out. The host
supplies any dummy bytes needed to clock out a target's response, so a
command, its dummy cycles and its data belong in one exchange. See the
[SPI wire example](../docs/wire-examples.md#exchange-two-bytes-on-spi-1-cs-1).

#### SPI request processing

After [request acceptance](#request-acceptance), a device continues in
this order and stops at the first row that applies. [Results](#results)
defines each status.

| Step | Condition | Result |
| ---: | --- | --- |
| 1..4 | [Request acceptance](#request-acceptance) | Discard, STALE_EPOCH or DUPLICATE |
| 5 | `cmd` is not `0x40` | UNKNOWN_COMMAND |
| 6 | TX set and `count` larger than `data`, reserved `flags` bits set, or a nonzero byte after the [payload](#spi-payload) | MALFORMED |
| 7 | `count` zero, TX and RX both clear, or `cs` not below `cs_count` | INVALID |
| 8 | Mode not advertised, LSB first without feature bit 0, or `flags` bit 3 differs from the `cs_high` bit of `cs` | UNSUPPORTED |
| 9 | `count > max_exchange` | LIMIT |
| 10 | Controller inhibited | CONTROLLER_INHIBITED |
| 11 | Execute once | OK, or BUS_TIMEOUT or BUS_ERROR with progress; unsafe cleanup returns INTERNAL and inhibits the channel |

Steps 1 to 10 do not touch any pin.

### SPI payload sizing

An exchange travels in one Output report and its result in one Input
report, so `max_exchange` MUST NOT exceed `R - 8`.
Channels SHOULD advertise that value unless the controller is smaller.

| Report size | Largest `max_exchange` | Example |
| ---: | ---: | --- |
| 64 (baseline) | 56 | Read 52 bytes after a four-byte flash read command and address |
| 300 | 292 | Program a 256-byte flash page after its four-byte command and address |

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

### Protocol versions

This document defines **OHBP 0.1**,
encoded as `protocol_major` `00` followed by `protocol_minor` `01`.

* **Major 0 is the draft series.** Each `0.minor` is a separate profile
  that may be incompatible with every other `0.minor`. A host MUST accept
  only the exact `0.minor` values it implements; the compatible-minor
  rules below do not apply to major 0.
* A frozen `0.minor` never changes. Any wire change after the freeze is a
  new minor, or major 1 once released. `0.0` is not assigned; hosts
  reject it.
* A major-0 device implements exactly the one profile it advertises.
* No major-0 implementation may claim released compatibility.

**Major 1 and later.** There is no negotiation. The Device Identity
report gives the device's highest supported version, and the device
always behaves as that minor.

* A new minor only adds compatible functionality: a device MUST keep
  every earlier minor's layouts, limits and error meanings.
* The host uses its highest implemented minor no greater than the
  advertised one of the same major, and fails before opening a channel
  if there is none. Incompatible changes require a new major.

Data reports carry no version; the host's chosen minor governs every
report on the interface. Device Identity and INFO layouts change within a
major only as the [layout extension policy](#layout-extension-policy)
allows.

### Discovery rules for both families

* Capabilities MUST remain constant until USB reset, reconfiguration or
  disconnect; a channel reset never changes them. The clock,
  `controller_state`, `reset_epoch` and the
  [diagnostics](#channel-diagnostics) are live state, not capabilities.
* All advertised combinations MUST work within the stated limits, subject
  to runtime errors. Never substitute another setting.
* Actual clock tolerance is implementation-specific; product
  documentation SHOULD state it.
* INFO that violates a constraint on a shared field, such as a reserved
  `controller_state`, a nonzero `reset` or a zero `operation_ms`, is
  invalid. Hosts
  reject invalid INFO as [validating INFO](openhidbus-host.md#validating-info)
  describes.

### Channel diagnostics

Every I²C and SPI INFO report carries two read-only counters for its
channel, at the same offsets in both families. They are diagnostic only:
no protocol decision depends on them, and they never replace a result,
`controller_state` or `reset_epoch`.

| Offset | Size | Field | Counts |
| ---: | ---: | --- | --- |
| 24 | 4 | `transactions` | Requests that entered execution, the final step of [I²C](#i²c-request-processing) or [SPI](#spi-request-processing) request processing, whatever the outcome |
| 28 | 4 | `faults` | Requests that entered execution and were answered `0x12..0x15`; NACKs, which probes and acknowledge polling produce in normal use, are excluded |

* Each counter is a `u32` that wraps modulo 2^32. All are zero after
  device initialization, including USB reset and reconnect, are never
  persisted and cannot be cleared; only the events above change them.
* Channel resets are counted by `reset_epoch`, not here.
* Both counters are best-effort: a device SHOULD count
  each event, MAY skip an update rather than take a lock, wait or extend
  cleanup, and MUST NOT count an event twice or count one that did not
  happen. Hosts treat them as lower bounds.
* Counting MUST NOT delay, alter or fail any transaction, response,
  reset or Feature request. Counters are part of the
  [consistent snapshot](#controller-state) and include every client's
  traffic.

### Layout extension policy

Within a major version, a later minor may extend the Device Identity
report and I²C and SPI INFO only as this table allows. In major 0 every
minor is a separate profile that hosts accept only exactly, so the last
column first binds hosts in major 1; until then the table constrains how
drafts evolve.

| Field | In 0.1 | A later minor MAY assign | Host seeing a newer compatible minor |
| --- | --- | --- | --- |
| I²C `features` bits 3..7; SPI `features` bits 1..3 | Zero | Optional capabilities that only make additional requests or field values valid | Ignore unknown bits; never use them |
| SPI `flags` bits 6..7 in requests | Zero; MALFORMED if set | Request options gated by a new SPI feature bit | Send only when advertised |
| I²C `std_clocks` bits 4..7 | Zero | Further guaranteed rates | Ignore unknown bits |
| Reserved bytes: offsets 8..9 and 32..62 in both families; I²C offsets 20..23 | Zero | Optional information | Ignore |
| Device Identity offsets 51..62 | Zero | Channel counts of a new bus family, or other optional information | Ignore |
| `controller_state`, `reset`, I²C `topology`, SPI `cs_count` and unused `cs_high` bits | Defined values only | Never extended | Reject unknown values: they govern safe use |

* A device sends zero in unassigned bits and bytes. Hosts reject nonzero
  unassigned bits and bytes for a version they implement.
* Interpret assignments by the version advertised in the
  [Device Identity report](#device-identity-report-0x01).
* No extension may change the meaning, limits or safe use of the base
  fields. Clock and reset writes never assign these bytes.

### Channel Feature writes

A host writes a channel's Feature report to set its clock or to reset it.
A write sets exactly one field, the clock or `reset`, and every other
data byte MUST be zero.

| Field | Offset | Purpose |
| --- | --- | --- |
| `clock_hz` | 12, 4 bytes | I²C: set the [exact clock](#i²c-channel-configuration). SPI: set a [clock ceiling](#spi-channel-configuration) |
| `reset` | 10, 1 byte | [Reset the channel](#channel-reset) |

**Rejection.** The device stalls a write with a nonzero byte other than
the one field, with both a clock and `reset`, or with a `reset` value other than 1. A
reset is accepted in every channel state. A clock write is also rejected
while the channel is inhibited, resetting or not Idle in the
[state machine](#per-channel-state-machine) (a request executing or a
response not yet delivered), and for the family-specific reasons.

**Commit.** An accepted clock write commits atomically before the control
request completes. It configures this channel only and generates no bus
traffic, select edges or flash writes. Each transfer uses the committed
clock throughout, through STOP or abort. INFO reads started after the
write completes reflect it until another clock write or a USB reset; a
channel reset never changes the clock.

**Initial clock.** Firmware MUST select a supported clock on
initialization and after USB reset or reconnect. There is **no protocol
default**; the host discovers the clock from INFO. Controller
re-initialization within a channel reset MUST restore the last committed
clock and verify that the controller produces it before the channel
becomes operational; otherwise the channel stays
[inhibited](#controller-state).

Hosts follow [host clock configuration](openhidbus-host.md#host-clock-configuration).

## Transactions and recovery

How a request travels, is correlated and completes, and how a channel
recovers from faults, resets and disconnection.

### Data reports

Each data report carries one complete request (Output) or response
(Input) as one HID report. OHBP has no fragmentation, sequence numbers
or reassembly; USB may carry a report in several packets, below OHBP, as
the [endpoint parameters](#interface-and-endpoints) describe. Requests and responses of a family share
one layout, defined in the [I²C](#i²c-data-report) and
[SPI](#spi-data-report) sections, which always starts with `id` at
offset 0 and `cmd` at offset 2. Offsets exclude the report ID.

**`id`** is the [transaction ID](#transaction-ids).

**`cmd`** in a request is the family's command. In the response the same
byte holds the [result status](#results).

**Echoed fields.** Every response echoes `id` and the family's fixed
fields exactly as received (I²C `address`; SPI `flags` and `cs`), even
when the request was rejected before execution, including
UNKNOWN_COMMAND, MALFORMED and DUPLICATE.

**Padding.** All bytes after a report's data MUST be zero. Nonzero padding
in a request returns MALFORMED; in a response it is an invalid reply.

**Report length.** Hosts MUST write exactly `R` bytes including the
report ID; [request acceptance](#request-acceptance) discards any other
length.

**Response correlation.** A response is matched to its request by the
data report ID, which names the channel, and `id`. Because each channel
has at most one outstanding request, the host knows the command, and so
the expected response layout, from the matching `id`. A device sends
at most one Input report for each accepted request, its primary
response, and no other Input report on that channel; only a reset or
disconnect, as in the [state machine](#per-channel-state-machine), can
leave a request without one. A response armed before a
[channel reset](#channel-reset) may still arrive after it; its
[`epoch`](#transaction-ids) marks it stale. Hosts validate
every response as described in
[validating a response](openhidbus-host.md#validating-a-response).

There is no magic, protocol version, direction or length field. The
version comes from the [Device Identity report](#device-identity-report-0x01),
the direction from the HID report type and the lengths from the counts.

### Transaction IDs

`id` is two bytes: **`seq`** at offset 0, nonzero, then **`epoch`** at
offset 1, the channel's `reset_epoch` as the host confirmed it. As a
little-endian u16 it is `epoch * 256 + seq`. The device checks it in
[request acceptance](#request-acceptance):

* **Epoch.** An `epoch` other than the current `reset_epoch` returns
  STALE_EPOCH: the channel was reset since the host confirmed its epoch,
  or the host never confirmed one. Hosts confirm the epoch with the
  [channel reset procedure](openhidbus-host.md#channel-reset-procedure)
  before their first request. Opening a channel therefore costs one
  reset, deliberately: a report from a previous owner can still carry
  the current epoch, and only a reset makes it stale.
* **Duplicate.** A request's `id` becomes the channel's last completed ID
  when its primary response is armed, whatever its status, including
  STALE_EPOCH and DUPLICATE, and stays so
  until replaced, a channel reset or device initialization. Immediate
  reuse of the whole `id` returns DUPLICATE regardless of payload. The
  device never replays cached data, and the earlier request's result
  stands. This is not general deduplication.

Both are host errors caught before any bus effect, not retry aids: fail
explicitly and never retransmit an uncertain transfer.

**Limits.** Under the host
[recovery rules](openhidbus-host.md#unknown-completion-and-recovery), an
uncertain or superseded request requires a channel reset before another
request is submitted. The device cannot enforce this; when the host
follows it, a late report carries an old `epoch` and matches no new
request. Epochs do not cover:

* a report that survives 256 channel resets, after which `epoch` wraps;
* a report from an earlier USB session: a USB reset starts a new session
  with `reset_epoch` 0, and hosts rely on
  [rediscovery](openhidbus-host.md#after-a-usb-reset-or-disconnect);
* concurrent clients sharing a channel without coordination, which
  violates [single ownership](openhidbus-host.md#ownership-and-concurrency).

### Request acceptance

An Output report whose ID is not the data report of an advertised
channel, for example `0x01`, a Feature ID or an unallocated ID, belongs
to no channel. The device discards it without a response or any state
change.

Every family starts processing an Output report with these steps, then
continues with its own table ([I²C](#i²c-request-processing),
[SPI](#spi-request-processing)), stopping at the first row that applies.
The family steps check the command, shape and reserved bits, values,
capabilities, limits and inhibition, and execute last; only execution can
produce bus progress.

| Step | Condition | Result |
| ---: | --- | --- |
| 1 | Received length is not `R` (some backends pass short or long writes unchanged), `seq` is zero, or the channel is resetting | Discard: no response, no ID record |
| 2 | Another request active (validating, executing or awaiting delivery of its response) | Discard: no response, no ID record |
| 3 | [`epoch`](#transaction-ids) differs from the channel's `reset_epoch` | STALE_EPOCH |
| 4 | `id` equals the [last completed ID](#transaction-ids) | DUPLICATE |

A report that passes step 2 is **accepted** and receives exactly one
primary response; see the [state machine](#per-channel-state-machine).

### Results

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire operation completed; exact success body required |
| `0x01 MALFORMED` | Invalid length field, reserved bits or padding |
| `0x02 STALE_EPOCH` | `epoch` of `id` is not the channel's current `reset_epoch` |
| `0x03 UNKNOWN_COMMAND` | Command not assigned for this channel's family |
| `0x04 UNSUPPORTED` | Capability, mode or address type not advertised, or `flags` select polarity differing from `cs_high` |
| `0x05 INVALID` | Invalid address or select, zero SPI count or no SPI direction |
| `0x06 LIMIT` | Exceeds an advertised limit |
| `0x07 BUS_BUSY` | I²C bus currently unavailable before START; later retry may proceed without device reset |
| `0x08 DUPLICATE` | Last completed request ID reused |
| `0x0a CONTROLLER_INHIBITED` | Valid command not started because safe controller operation has not been established |
| `0x10 ADDRESS_NACK` | I²C address phase rejected |
| `0x11 DATA_NACK` | I²C data byte rejected |
| `0x12 ARBITRATION_LOST` | Lost I²C bus ownership |
| `0x13 BUS_TIMEOUT` | Clock-stretch limit or abort cutoff reached |
| `0x14 BUS_ERROR` | Other controller failure during execution |
| `0x15 INTERNAL` | Safe controller state lost while processing this operation; completion unknown and the channel is inhibited |

**Unassigned values.** Every status not in this table is a protocol
error, never success. The gaps `0x09` and `0x0b..0x0f` are kept
for later pre-execution conditions; no value is available for
implementation-specific use.

**Family-specific statuses.** SPI never returns BUS_BUSY, ADDRESS_NACK,
DATA_NACK or ARBITRATION_LOST; hosts treat them on SPI as protocol
errors.

**What each result means for execution.** A status describes only the
submitted request:

| Statuses | Submitted request | Counts and body |
| --- | --- | --- |
| `0x01..0x0a` | Rejected before execution; it generated no bus activity | Zero counts, empty body |
| `0x10..0x14` | Entered execution and stopped with a bus or controller error; cleanup was safe | [Progress counts](#progress-counts), empty body |
| `0x15 INTERNAL` | Completion unknown: execution, or a device fault before it, left the controller in an unsafe state | Zero counts, empty body |
| `0x00 OK` | Completed entirely | Exact success body |

* **CONTROLLER_INHIBITED** says nothing about earlier operations or the
  physical bus, and changes no state.
* **INTERNAL** is sent only after inhibition is published, as in
  [controller state](#controller-state), and means completion unknown
  wherever it arose. Deterministic pre-execution checks never return it.
* Even zero progress counts do not prove the absence of side effects.

#### Progress counts

Errors `0x10..0x14` carry progress, and `data` is empty. On I²C progress
is the response's `write_count` and `read_count`; on SPI it is the
response's `count`, the number of complete clocked bytes whatever the
direction bits. Counts
are zero for every other error.

* Counts are confirmed complete bytes: only ACKed writes on I²C, and
  complete clocked bytes on SPI. An incomplete current octet is not counted.
* The I²C write count covers only payload bytes in `data`; address
  phases are never counted. An ADDRESS_NACK on the first address phase
  therefore reports counts 0 and 0. An ADDRESS_NACK on the address-read
  after Sr reports the full `write_count` already written and
  `read_count` zero. For example, a write-read with `write_count` 1 whose
  read address is NACKed returns ADDRESS_NACK with counts 1 and 0. The
  counts alone do not show whether a write-only transfer failed at the
  address or at its first payload byte; the status does.
* Use `0xffff` for a count that cannot be established, and only for a
  count the operation uses. Otherwise never exceed the request.
* No partial read data is returned.
* ARBITRATION_LOST uses the same rules. Arbitration loss never generates
  STOP; releasing the controller drive is the required cleanup action.

### Per-channel state machine

Each channel runs this state machine independently. It applies to channel
commands; Feature reports do not change it, except a channel reset.

Each accepted request MUST produce exactly one primary response unless a
channel reset, USB reset or disconnect supersedes it before delivery. A
discarded request produces no response, and the device sends no other
Input report on the channel.

| State | Event | Required action and next state |
| --- | --- | --- |
| Any | Output report discarded by [request acceptance](#request-acceptance) | No response, ID record or state change |
| Idle | Output report accepted | Validate |
| Validate | Request | Apply the family's request-processing table; Respond on error; otherwise Execute |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
| Respond | Primary operation response delivered to the USB host | Release primary response state and return to Idle |
| Any | [Channel reset](#channel-reset) accepted | Publish state 2, discard queued Output reports; enter Resetting |
| Resetting | Reset procedure finished | Publish the new `reset_epoch` and state 0 or 1; Idle with no response |
| Any | USB reset, configuration change or detach while powered | Abort, invalidate pending work and reports, and initialize; see [USB reset and disconnect](#usb-reset-and-disconnect) |
| Any | Power loss | All state lost; initialize at power-up |

* Because the OUT endpoint is shared, the device MUST NOT withhold or
  stall it because one channel is busy. It MUST NOT replace the current
  result, queue another command or dispatch it in parallel on that
  channel.
* Hold a pending response until delivered or reset; do not abandon it on
  an execution timeout.
* **Delivery before the next request.** A host that sends its next
  request only after receiving the previous response never has it
  discarded: the device MUST recognise that delivery first, as
  [scheduling independent channels](openhidbus-device.md#scheduling-independent-channels)
  describes.
* Other channels MUST remain serviceable.

### Controller state

`controller_state` in [I²C INFO](#i²c-info-capabilities) and
[SPI INFO](#spi-info-capabilities) is 0 operational, 1 inhibited or 2
resetting; other values are reserved. It is local to one channel and
reports neither bus idle nor target health. Inhibition and recovery on
one channel MUST NOT change a sibling's state.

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

A channel reset returns one I²C or SPI channel to Idle with no work, no
pending response and no ID history. It is the single recovery tool for a
channel; hosts follow the
[channel reset procedure](openhidbus-host.md#channel-reset-procedure).

`reset_epoch` in INFO is 0 after device initialization, including USB
reset or reconnect, and increments by one, wrapping 255 to 0, each time a
channel reset completes. It is only compared for change.

**Request.** Write `reset` 1 as a
[channel Feature write](#channel-feature-writes); see the
[reset example](../docs/wire-examples.md#read-register-0x10-on-i²c-0-address-0x50).

**Device.** Accept a reset in every channel state, including busy,
inhibited and resetting. Complete the control request promptly, without
waiting for the steps below or blocking in a USB callback; completion
means only that the reset was accepted. At acceptance:

1. Publish `controller_state` 2 (resetting).
2. Discard every Output report for this channel received or buffered
   before the reset was accepted, whether executing, queued or still held
   by the endpoint or driver.

Then, asynchronously:

3. Abort any executing request as at the [abort cutoff](#deadlines). On
   I²C attempt STOP if still in control, never after arbitration loss; on
   SPI apply the [SPI abort sequence](openhidbus-device.md#spi-abort-sequence).
4. Discard any undelivered response and arm no new Input report for work
   accepted before the reset. Withdraw any Input report for this channel
   still queued on the IN endpoint where the USB stack allows it. A
   report that cannot be withdrawn is left to be delivered as
   [stale](#transaction-ids) and never delays steps 5 to 7.
5. Clear the channel's transaction-ID history.
6. Reinitialize the controller, with
   every SPI select inactive, and restore and verify the committed clock.
   A reset never changes the clock.
7. When steps 3 to 6 are complete, increment `reset_epoch` and publish
   `controller_state` 0 if the family's safe-resume conditions hold,
   otherwise 1, in one atomic update. The channel is then Idle.

**Timing.** Steps 3 to 6 finish within `operation_ms` of the accepted
reset write that started the reset, regardless of USB delivery; a
joining reset never extends it. Step 7 follows
without waiting for USB. Meanwhile the channel stays in state 2 and
sibling channels are unaffected; see
[channel reset execution](openhidbus-device.md#channel-reset-execution).
A device MUST size `operation_ms` so that this holds. A reset whose
cleanup fails still completes, leaving the channel inhibited.

**Overlapping resets.** A reset accepted while the channel is resetting
joins the reset in progress and changes nothing: the abort, discards and
cleanup already under way cover it, and `reset_epoch` still increments
once.

**Limits.** A reset MUST NOT generate bus traffic other than the step-3
I²C STOP or SPI abort sequence, and MUST NOT affect another channel. It
does not undo or reveal the bus effects of an aborted or lost transfer,
prove that the physical bus is idle or free a target holding SDA low,
which 0.1 leaves to a power cycle. An aborted
transfer has unknown completion; never replay it automatically.

### Independent channels

* Channels MUST maintain separate request, response and controller state,
  transaction-ID history and deadlines.
* A device MUST permit simultaneous bus execution on independent
  controllers; it MUST NOT serialize their bus-active intervals solely
  because of OHBP. Reports of different channels may be interleaved.
* **Delivery is shared.** Independence covers execution, not delivery:
  every channel's Input reports leave through the one interrupt IN
  endpoint. The device arbitrates ready reports fairly between channels,
  as the [device reference](openhidbus-device.md#scheduling-independent-channels)
  requires, but if the host stops reading, delivery stalls for all
  channels; hosts keep reading, as
  [ownership and concurrency](openhidbus-host.md#ownership-and-concurrency)
  requires.
* Expose one channel per independent physical bus, not aliases for the
  same wires. For mutually exclusive pin mappings, expose only the active
  configuration until re-enumeration.
* No synchronized starts, cross-channel ordering or atomicity are
  promised.
* Multiple I²C target addresses or SPI chip selects on one controller use
  that same channel and are serialized; OHBP does not promise concurrent
  transactions on one controller.

### Deadlines

**Execution.** `operation_ms` bounds execution from complete Output
report receipt to result ready, including validation, worst-case I²C
acquisition, abort and cleanup. USB delivery and host latency lie
outside it.

* The device MUST determine an abort cutoff early enough to reserve
  worst-case abort, cleanup and result preparation within that budget.
* If an executing transfer remains incomplete at the cutoff, abort it; do
  not wait until the result-ready deadline to begin cleanup. Return
  BUS_TIMEOUT if cleanup is safe, or INTERNAL if it is not.
* For I²C acquisition before START, return BUS_BUSY instead when
  qualification cannot complete before the cutoff. Preserve an earlier bus
  failure as specified by the [bus rules](openhidbus-device.md#bus-errors).
* The cutoff is internal and may depend on the operation; only a
  definitive result within `operation_ms` is observable.

`operation_ms` is a channel-wide bound on the complete result. It is not
a per-target guarantee of tolerated clock stretching, nor an instant at
which abort must begin. There is no per-request device timeout; a host's
local timeout or cancellation does not abort the bus operation, see
[host waits](openhidbus-host.md#host-waits).

### USB reset and disconnect

Each of these events ends the USB session of every channel at once.
They differ in whether the device stays powered and can still act:

| Event | Device powered | What the device observes |
| --- | --- | --- |
| **USB reset**: reset signalling on an attached port, for example a host port reset or re-enumeration | Yes | A bus reset |
| **Configuration change**: `SET_CONFIGURATION`, including to 0 or to the current value | Yes | The control request |
| **Disconnect with power loss**: a bus-powered adapter unplugged, or its supply removed | No | Nothing until power-up |
| **Detach while powered**: the cable of a self-powered adapter removed | Yes | VBUS loss if it senses VBUS; otherwise only an idle bus, as in suspend |

**USB reset or configuration change.** The device:

* aborts active work safely as soon as it observes the event, as a
  [channel reset](#channel-reset) does, without waiting for enumeration,
  and releases bus resources and restores inactive selects before
  accepting new transfers;
* invalidates all pending requests, ID history, queued and held responses
  and late driver completions, and never resumes an interrupted transfer;
* initializes every channel as at power-up: `reset_epoch` 0, diagnostic
  counters 0, a supported clock selected, and safe resume re-checked as
  for any [inhibition re-evaluation](#controller-state). A channel whose
  cleanup cannot establish it enumerates with `controller_state` 1.

**Disconnect with power loss.** No device obligation can be met while
unpowered. An executing transfer stops wherever power fails, possibly
within a byte, without STOP or a controlled select deassertion. At the
next power-up the device initializes as above. Product documentation
SHOULD state its bus pin behaviour while unpowered and during power-up,
for example floating or pulled lines and any back-powering from target
supplies.

**Detach while powered.** A device that senses VBUS MUST act on its loss
as on a USB reset; one that cannot follows the suspend rules below. The
USB reset that begins every reconnection discards any held response.

**Suspend.** USB suspend and resume change no OHBP state. Work already
executing still finishes or aborts within `operation_ms`; its response
is held and sent after resume. A device that loses its state during
suspend MUST behave as after a USB reset. A held response is
discarded if a USB reset rather than resume ends the suspend.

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
* **Endpoint parameters.** Each data report is one interrupt transfer
  of exactly `R` bytes, never combined with another report. When `R`
  exceeds the endpoint's `wMaxPacketSize`, USB and the HID class carry
  the report in several packets; OHBP adds no packet rules. A device
  acts on an Output report only once all `R` bytes have arrived, and
  discards a transfer of any other length without affecting the next.
  How firmware assembles and ends multi-packet transfers, including any
  zero-length packet when `R` is a multiple of `wMaxPacketSize`, and
  which sizes it supports are implementation-defined: a device declares
  only an `R` its USB stack receives and sends as complete reports.
  The [baseline](#report-sizes) has `R` and `wMaxPacketSize` both 64, one
  packet per report. OHBP requires a full- or high-speed device. Devices
  SHOULD request the shortest polling interval they can service:
  * full speed: `bInterval` 1 (1 ms);
  * high speed, where the period is `2^(bInterval-1)` microframes:
    `bInterval` 1 to 4 (125 µs to 1 ms).

  A report of `k` packets needs at least `k` polling intervals, unless
  a high-speed endpoint is high-bandwidth. This latency is outside
  `operation_ms`.
* No transfer body contains a channel number. USB interface numbers,
  paths, VID/PID and strings are transport metadata, not channel numbers.

### Report descriptor

The descriptor MUST declare Feature report `0x01` and, for each advertised
channel, exactly the reports in the
[allocation](#report-id-allocation).

* The descriptor's Report Count counts **data bytes excluding the ID** for
  Report Size 8.
* Output data reports travel only through interrupt OUT and Input data
  reports only through interrupt IN. The device MUST stall a control
  transfer using `SET_REPORT(Output)`, `GET_REPORT(Output)` or
  `GET_REPORT(Input)`; such a transfer MUST NOT enter the data-report
  state machine.
* Other HID class requests, such as `SET_IDLE`, `GET_IDLE` and
  `SET_PROTOCOL`, MAY be stalled and MUST NOT change any OHBP state.
  Hosts MUST NOT depend on them.

A report ID is a HID global item, so it applies to every following main
item until changed. This template declares an adapter with one I²C and
one SPI channel and 63 data bytes in each direction (hex):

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
once per direction. Add the same lines for each additional channel.

| Usage | Meaning |
| --- | --- |
| `0x4842` | OHBP interface (Application collection) |
| `0x02` | Request |
| `0x03` | Response |
| `0x04` | Device Identity |
| `0x05` | I²C INFO |
| `0x06` | SPI INFO |

The report ID, not the usage, identifies the channel.

### Report sizes

Every data report, Output and Input, on every channel has one size `R`,
including the one-byte ID, read from the
[report descriptor](#report-descriptor).

* **Interoperability baseline.** `R = 64`, one report per 64-byte
  full-speed interrupt packet with the
  [baseline endpoints](#interface-and-endpoints). Devices SHOULD use it.
  Every conforming host library MUST support it. This is **not** a
  universal HID limit.
* **Other sizes (optional).** `11 <= R <= 1024`, within the
  [endpoint parameters](#interface-and-endpoints), at full or high
  speed. The minimum
  fits one data byte after the ten fixed I²C bytes, including the report
  ID; the maximum bounds device buffers. Hosts support other sizes only
  as [trust](openhidbus-host.md#trust) allows.
* Use the actual Report Count (a wider item if needed) and endpoint
  configuration. Never derive `R` from the packet size; the descriptor
  defines it.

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
  [diagnostic counters](#channel-diagnostics) reveal the amount and
  outcome of every client's traffic on a channel, though never payload;
  applications needing isolation must own the adapter exclusively.
* **Denial of service.** One owner can hold a channel indefinitely; a
  host that stops reading Input reports stalls delivery on every channel
  ([delivery is shared](#independent-channels)); tight Feature polling
  can crowd the control endpoint ([host waits](openhidbus-host.md#host-waits)).
  Bus execution and channel resets still meet their deadlines, and the
  effect is confined to that adapter.

## Conformance coverage

Every normative rule MUST have at least one conformance vector before a
minor is frozen. Vector naming and the report-visible groups are defined
in [OHBP conformance coverage](openhidbus-conformance.md); host and
device groups are in their references. Vectors run against fakes;
hardware runs are separate evidence and never substitute for them.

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

**Adding a bus family** requires an approved specification change
before any binding ships. It assigns a 32-ID report block aligned to
`0x20` from `0x60..0xFF`, command codes from the same range below `0xf0`,
a channel count in the Device Identity reserved bytes, its own family
chapter with a bounded INFO layout with controller state and [channel reset](#channel-reset), and
explicit transaction, error and safety semantics with conformance
vectors. It never repurposes existing report IDs, feature bits or
command codes. The [extension guide](../docs/extending.md) describes the
process. Open design questions are tracked in
[open questions](../docs/open-questions.md); none blocks 0.1.

## Specification and ownership

OHBP is specified in four normative documents. This document is the
authoritative wire contract; the companions are normative for their own
role and cannot change or relax it:

| Document | Owns |
| --- | --- |
| This document | Report ID allocation, Device Identity, the [I²C](#i²c-channels) and [SPI](#spi-channels) channel definitions, shared channel rules (commands, versions, diagnostics, data reports, results, state, reset, timing), HID binding and security considerations |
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
