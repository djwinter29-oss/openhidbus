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
peripheral on the bus. `R_i` is the size of channel `i`'s data reports,
Output and Input, including the report ID. Every I²C or SPI channel has
its own `R_i`: the family and index together identify the channel, so
I²C 0 and SPI 0 can have different sizes. See [report sizes](#report-sizes).
`L` is the largest `R_i` on the interface. For report processing,
*complete* means the transfer carrying the report has ended and holds all
`R_i` bytes, as [report framing](#report-framing) defines; *accepted for
correlation* means the complete report passed the shared acceptance
checks; *executed* means
family-specific validation reached the bus-operation step. These are
distinct events: a complete report may be discarded, and an accepted
report may receive a pre-execution result without bus activity.

## Report ID allocation

| Report ID | Name | Type | Direction / access | Size including ID | Purpose |
| --- | --- | --- | --- | --- | --- |
| `0x00` | None | None | None | None | Unused; every OHBP report is numbered |
| `0x01` | [Device Identity report](#device-identity-report-0x01) | Feature | Device to host, control endpoint; read-only | 64 bytes | Protocol version, adapter identity, firmware and channel counts |
| `0x20 + 2i` | [I²C INFO](#i²c-info-capabilities) | Feature | Control endpoint; read, and write for the [clock setting](#i²c-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of I²C channel `i` |
| `0x21 + 2i` | [I²C data](#i²c-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R_i` | One complete request (Output) or response (Input) for I²C channel `i`; one HID report |
| `0x40 + 2i` | [SPI INFO](#spi-info-capabilities) | Feature | Control endpoint; read, and write for the [clock ceiling](#spi-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of SPI channel `i` |
| `0x41 + 2i` | [SPI data](#spi-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R_i` | One complete request (Output) or response (Input) for SPI channel `i`; one HID report |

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
  * a Feature request whose report ID is neither Device Identity `0x01`
    nor a Feature report in the [allocation](#report-id-allocation) for
    an advertised channel, including a data report ID such as `0x21` or
    `0x41`;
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
  request shape above. Device Identity is read-only and every write to
  `0x01` is stalled. The device rejects a write by stalling the control
  request, which changes nothing and does not say why. There is no
  response report.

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
* Every byte before the first `0x00` MUST be printable ASCII
  (`0x20..0x7E`). Every byte after the first `0x00` MUST itself be
  `0x00`: embedded NUL followed by a non-NUL byte is invalid. A host
  MUST reject such an INFO-bearing Identity report and MUST NOT infer a
  name from either value.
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
| 8 | 2 | `report_size` | Descriptor-derived `R_i`, including the report ID |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 4 | `reset_epoch` | Number of completed [channel resets](#channel-reset) in this USB session |
| 15 | 1 | `reserved` | Zero |
| 16 | 4 | `clock_hz` | Current nominal clock in Hz, 1..1000000; [writable](#i²c-channel-configuration) |
| 20 | 1 | `std_clocks` | Standard clocks the channel always accepts |
| 21 | 1 | `topology` | 1: single master; other values reserved |
| 22 | 2 | `stretch_ms` | Clock-stretch limit in milliseconds; 0 means none |
| 24 | 16 | `reserved` | Zero |
| 40 | 8 | diagnostics | [Channel diagnostics](#channel-diagnostics) counters |
| 48 | 15 | `reserved` | Zero |

**`report_size`** is the exact `R_i` declared by the paired data reports
in the HID descriptor, including the report ID. It is static discovery
data and MUST match the descriptor; the descriptor remains authoritative.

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
| 0 | 1 | `seq` | Transaction sequence; echoed in the response |
| 1 | 4 | `epoch` | Channel reset generation; echoed in the response |
| 5 | 1 | `cmd` | Request: `0x20` I2C_TRANSFER. Response: result status, `0x00` OK |
| 6 | 2 | `address` | [Target address](#target-address); echoed in the response |
| 8 | 2 | `write_count` | Request: payload bytes to write. Response: payload bytes written |
| 10 | 2 | `read_count` | Request: bytes to read. Response: bytes read |
| 12 | `R_i - 13` | `data` | Request: payload bytes to write. Response: bytes read. Then zero padding |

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
report. `data` holds `R_i - 13` bytes, so `max_write` and `max_read` MUST
NOT exceed `R_i - 13`. The I²C report size and both limits are selected
for the channel independently of every sibling channel.

Channels SHOULD advertise those values unless the controller is smaller.

| Report size | Largest `max_write` | Largest `max_read` | Example |
| ---: | ---: | ---: | --- |
| 63 | 50 | 50 | Small channel beside a larger one; see the [size rule](#channel-size-invariant) |
| 64 (baseline) | 51 | 51 | Read a 32-byte EEPROM page with a two-byte offset |
| 271 | 258 | 258 | Write a 256-byte EEPROM page with a two-byte offset |

* Register or memory offsets sent in `data` count toward `max_write`; the
  `address` field and the other fixed fields do not. For example, a
  combined read using a two-byte offset needs `w=2`, `r=32`.
* These are controller capacities, not guarantees about a target chip.
  Applications must respect the target's page boundaries and write-cycle
  timing.

#### Execution budget

Devices and hosts MUST reject an impossible execution budget. At the
current `clock_hz` and at every rate advertised in `std_clocks`, every
supported maximum transfer MUST satisfy:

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

**Worked examples.** A seven-bit write-read with `w=258`, `r=256`,
one address byte per phase and three condition allowances requires
`9 * (258 + 256 + 2) + 3 = 4647` clock periods. At 100 kHz,
`operation_ms=46` fails (`4,600,000 < 4,647,000`), while 47 ms passes
the nominal inequality (`4,700,000 >= 4,647,000`). For a ten-bit
standalone read of 32 bytes, `address_bytes=3` and `conditions=3`,
requiring 318 periods; 3 ms at 100 kHz fails and 4 ms passes. Passing
does not guarantee completion under stretching or other runtime
conditions.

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
| 8 | 2 | `report_size` | Descriptor-derived `R_i`, including the report ID |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 4 | `reset_epoch` | Number of completed [channel resets](#channel-reset) in this USB session |
| 15 | 1 | `reserved` | Zero |
| 16 | 4 | `clock_hz` | Committed nominal SCK rate in Hz; [writable](#spi-channel-configuration) as a ceiling |
| 20 | 4 | `min_hz` | Lowest committable nominal SCK rate in Hz, defined below |
| 24 | 4 | `max_hz` | Highest committable nominal SCK rate in Hz, defined below |
| 28 | 12 | `reserved` | Zero |
| 40 | 8 | diagnostics | [Channel diagnostics](#channel-diagnostics) counters |
| 48 | 15 | `reserved` | Zero |

`controller_state`, `operation_ms`, `reset`, `reset_epoch`, `clock_hz`
and the diagnostics have the same offsets as in I²C INFO.
`report_size` is the exact descriptor-derived `R_i`, including the report
ID, and has the same consistency rule as in I²C INFO.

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
`0 < min_hz <= clock_hz <= max_hz`. OHBP imposes no additional upper
bound on SCK beyond the representable `u32` range. `max_hz` is the
adapter's hardware and wiring limit, not a target capability guarantee.
`clock_hz` and a requested ceiling constrain nominal SCK,
not every instantaneous physical frequency: oscillator tolerance and
jitter may put measured SCK above the nominal value. Hosts and system
integrators MUST account for the adapter's documented tolerance when
checking a target's maximum rate.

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
| 10 | `R_i - 11` | `data` | Request: the [payload](#spi-payload) set by TX. Response: received bytes. Then zero padding |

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
report, so `max_exchange` MUST NOT exceed `R_i - 11`. The SPI report size
and exchange limit are selected for the channel independently of every
sibling channel.
Channels SHOULD advertise that value unless the controller is smaller.

| Report size | Largest `max_exchange` | Example |
| ---: | ---: | --- |
| 64 (baseline) | 53 | Read 49 bytes after a four-byte flash read command and address |
| 511 | 500 | Exchange 500 bytes in one chip-select interval |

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
* A major-1 or later channel epoch mechanism MUST preserve at least the
  32-bit, non-wrapping, per-USB-session generation space defined here.
  Any later mechanism MUST state its collision behavior, including
  exhaustion and USB-session transition rules, numerically.

Data reports carry no version; the host's chosen minor governs every
report on the interface. Device Identity and INFO layouts change within a
major only as the [layout extension policy](#layout-extension-policy)
allows.

### Discovery rules for both families

* Capabilities, including `report_size`, MUST remain constant until the
  USB session ends: USB reset, reconfiguration, detach, reconnect or
  loss of power. A channel reset and a non-stalled `SET_INTERFACE` do
  not change them. The clock,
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
| 40 | 4 | `transactions` | Requests that entered execution, the final step of [I²C](#i²c-request-processing) or [SPI](#spi-request-processing) request processing, whatever the outcome |
| 44 | 4 | `faults` | Requests that entered execution and were answered `0x12..0x15`; NACKs, which probes and acknowledge polling produce in normal use, are excluded |

* Each counter is a `u32` that wraps modulo 2^32. All are zero after
  device initialization, including USB reset and reconnect, are never
  persisted and cannot be cleared; only the events above change them.
* Channel resets are counted by `reset_epoch`, not here.
* Both counters are best-effort: a device SHOULD count
  each event, MAY skip an update rather than take a lock, wait or extend
  cleanup, and MUST NOT count an event twice or count one that did not
  happen. Values are modulo-2^32 observations, not exact lifetime totals.
  Because updates may be skipped and either counter may wrap, a difference
  between snapshots does not necessarily equal the number of events in
  that interval. Updates to `transactions` and `faults` are independent;
  hosts MUST NOT infer an exact relationship between them.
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
| Reserved bytes: offset 15 and offsets 24..39 and 48..62 in I²C INFO; offset 15 and offsets 28..39 and 48..62 in SPI INFO | Zero | Optional information | Ignore |
| Device Identity offsets 51..62 | Zero | Optional information that does not change shared framing or channel safety; a new bus-family count requires the compatibility scope below | Ignore |
| `controller_state`, `reset`, I²C `topology`, SPI `cs_count` and unused `cs_high` bits | Defined values only | Never extended | Reject unknown values: they govern safe use |

* A device sends zero in unassigned bits and bytes. Hosts reject nonzero
  unassigned bits and bytes for a version they implement.
* Interpret assignments by the version advertised in the
  [Device Identity report](#device-identity-report-0x01).
* No extension may change the meaning, limits or safe use of the base
  fields. Clock and reset writes never assign these bytes.

**Compatible minor scope.** A major-1 or later minor may assign only
optional capabilities or optional information that does not change the
base report layouts, channel bounds, transaction boundaries or status
meanings of an earlier implemented minor. A host that sees an unknown
capability bit MUST ignore it unless the extension table assigns it to
the implemented minor. Each family or command requires a separate
wire-level assignment and conformance definition; a new bus family is not
merely an ignored count in the reserved Device Identity bytes.
Compatibility rules that are needed because a new family changes
descriptor-wide framing, shared endpoint recovery or interface
selection MUST require a major or a profile explicitly incompatible with
the base major rather than being treated as transparent minor additions.

### Channel Feature writes

A host writes a channel's Feature report to set its clock or to reset it.
A write sets exactly one field, the clock or `reset`, and every other
data byte MUST be zero.

| Field | Offset | Purpose |
| --- | --- | --- |
| `clock_hz` | 16, 4 bytes | I²C: set the [exact clock](#i²c-channel-configuration). SPI: set a [clock ceiling](#spi-channel-configuration) |
| `reset` | 10, 1 byte | [Reset the channel](#channel-reset) |

The exact request shapes are:

| `clock_hz` | `reset` | Every other data byte | Result |
| ---: | ---: | --- | --- |
| Nonzero | 0 | Zero | Validate and commit a clock write |
| 0 | 1 | Zero | Accept a channel reset |
| Any other combination | Any | Any | Stall; no state change |

A reset is accepted in every channel state unless the 32-bit epoch has
reached its exhaustion value. A clock write is also rejected while the
channel is inhibited, resetting or not Idle in the
[state machine](#per-channel-state-machine), and for family-specific
reasons. A reset is never encoded by a value other than 1, and a clock
write never carries a reset value.

**Commit.** An accepted clock write commits atomically before the control
request completes. It configures this channel only and generates no bus
traffic, select edges or flash writes. Each transfer uses the committed
clock throughout, through STOP or abort. INFO reads started after the
write completes reflect it until another clock write or a USB reset; a
channel reset never changes the clock. A clock write is not persisted
across any USB session end: USB reset, reconfiguration, a non-stalled
`SET_INTERFACE`, detach or power loss. A read begun after the session
end must rediscover it rather than use a cached clock.

**Initial clock.** Firmware MUST select a supported clock on
initialization and after USB reset or reconnect. There is **no protocol
default**; the host discovers the clock from INFO. Controller
re-initialization within a channel reset MUST restore the last committed
clock and verify that the controller produces it before the channel
becomes operational; otherwise the channel stays
[inhibited](#controller-state).

The committed clock is nominal. A device MUST NOT represent a controller
or oscillator frequency as exact. Product documentation SHOULD state the
actual physical tolerance or jitter that affects target compatibility. A host uses
`clock_hz` and the device's documented tolerance to evaluate bus limits;
it MUST NOT infer measured frequency from the protocol value.

Hosts follow [host clock configuration](openhidbus-host.md#host-clock-configuration).

## Transactions and recovery

How a request travels, is correlated and completes, and how a channel
recovers from faults, resets and disconnection.

### Data reports

Each data report carries one complete request (Output) or response
(Input) as one HID report. OHBP has no fragmentation sequence numbers or
reassembly; USB may carry a report in several packets, below OHBP, as
[report framing](#report-framing) describes. The
per-request `seq` field described below correlates a complete transaction
and does not enumerate fragments. Requests and responses of a family
share one layout, defined in the [I²C](#i²c-data-report) and
[SPI](#spi-data-report) sections. The layout always starts with `seq` at
offset 0, `epoch` at offsets 1..4 and `cmd` at offset 5. Offsets exclude
the report ID.

**`id`** is the [transaction ID](#transaction-ids).

**`cmd`** in a request is the family's command. In the response the same
byte holds the [result status](#results).

**Echoed fields.** Every response echoes `id` and the family's fixed
fields exactly as received (I²C `address`; SPI `flags` and `cs`), even
when the request was rejected before execution, including
UNKNOWN_COMMAND, MALFORMED and DUPLICATE.

**Padding.** All bytes after a report's data MUST be zero. Nonzero padding
in a request returns MALFORMED; in a response it is an invalid reply.

**Report length.** A logical report contains exactly `R_i` bytes including
the report ID. [Report framing](#report-framing) defines how a device
finds its end and which other transfers it discards.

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

`id` is five bytes: nonzero **`seq`** at offset 0 followed by the
four-byte little-endian **`epoch`** at offsets 1..4. `epoch` is the
channel's `reset_epoch` as the host confirmed it. Numerically, `id` is
`epoch * 256 + seq`. The value is treated as a 40-bit correlation token;
hosts do not perform arithmetic that depends on a machine integer type.
The device checks it in [request acceptance](#request-acceptance):

* **Epoch.** An `epoch` other than the current `reset_epoch` returns
  STALE_EPOCH: the channel was reset since the host confirmed its epoch,
  or the host never confirmed one. Hosts confirm the epoch with the
  [channel reset procedure](openhidbus-host.md#channel-reset-procedure)
  before their first request. Opening a channel therefore costs one
  reset, deliberately: a report from a previous owner can still carry
  the current epoch, and only a reset makes it stale.
* **Duplicate.** A request's `id` becomes the channel's last completed ID
  when its primary response is armed for the current epoch, whatever its
  family-specific or execution status, and stays so
  until replaced, a channel reset or device initialization. Immediate
  reuse of the whole `id` returns DUPLICATE regardless of payload. The
  device never replays cached data, and the earlier request's result
  stands. A STALE_EPOCH response and a DUPLICATE response MUST NOT
  replace the last completed ID, so an intervening rejected request
  cannot erase the protection for an earlier current-epoch request.
  This is not general deduplication.

* **Sequence progression.** After a confirmed reset, the first new
  request uses `seq = 1`. Subsequent new requests increment the sequence
  by one. When the current `seq` is `255`, the next `seq` is `1`;
  `seq = 0` never
  identifies a request: the device always discards it, which a
  [flush](#abandoned-output) relies on. The device computes duplicate protection only
  over the complete `id` whose primary response it most recently armed for
  the current epoch,
  not across every older sequence. The host MUST avoid that exact last
  completed `id` and MUST NOT use an older ID as general retransmission
  protection. Sequence zero and epoch mismatch are host errors caught
  before any bus effect, not retry aids: fail explicitly and never
  retransmit an uncertain transfer.

  The 8-bit sequence is deliberately bounded for the 0.1 stop-and-wait
  channel model. It wraps from `255` to `1` within an epoch. Wrap remains
  safe because OHBP permits only one request per channel at a time and
  requires a channel reset before an uncertain or superseded request is
  followed by another request. The host therefore avoids immediate reuse
  of a completed ID and prevents wrap while an older result is uncertain.
  Duplicate detection applies only to the most recently completed full
  `id`. A future profile that
  changes the sequence width, permits pipelining or removes stop-and-wait
  correlation MUST define the changed collision and wrap behavior and
  require an incompatible-profile or major-version change.

**Limits.** Under the host
[recovery rules](openhidbus-host.md#unknown-completion-and-recovery), an
uncertain or superseded request requires a channel reset before another
request is submitted. The device cannot enforce this; when the host
follows it, a late report carries an old `epoch` and matches no new
request. Epochs do not cover:

* a report from an earlier USB session. Every session restarts at
  `reset_epoch` 0, so its first request normally has epoch 1 and `seq` 1,
  as in the session before. Hosts MUST use a
  [backend](#host-backends) that never delivers an Input report from an
  earlier session;
* concurrent clients sharing a channel without coordination, which
  violates [single ownership](openhidbus-host.md#ownership-and-concurrency).

**Cross-session isolation.** Because `reset_epoch` starts at zero after
every USB session, it is a per-session generation, not a globally unique
identifier. OHBP 0.1 provides no session identifier in a report and does
not itself prevent an identical `id` from occurring in a later USB
session. A host backend MUST therefore guarantee that it never exposes
Input reports from an earlier USB session and, when this guarantee is
not available, it MUST reject the OHBP interface. A host MUST use the
channel-reset procedure after reconnection before submitting a request.

**Epoch exhaustion.** `reset_epoch` never wraps. At `0xffffffff` the
device stalls further reset writes without any state change, and accepts
requests with that epoch until a new USB session restarts it at 0.

### Request acceptance

Only a complete report for an advertised channel reaches this section;
[report framing](#output-transfers) discards every other transfer. Every
family starts with these steps, then continues with its own table
([I²C](#i²c-request-processing), [SPI](#spi-request-processing)),
stopping at the first row that applies.

**When it is evaluated.** The device evaluates these steps once per
report against the channel state at transfer end. It MUST first observe
an IN completion already recorded by the USB controller for the channel.
A host that receives a complete response and sends the next request is
never discarded when that IN completion is established before request
validation. If the response delivery acknowledgement is lost, the host
cannot prove delivery; it MUST follow [unknown-completion and recovery](openhidbus-host.md#unknown-completion-and-recovery)
rather than assume the request was accepted. The channel's state when
the transfer began does not matter, except for a reset (step 1).

The family steps check the command, shape and reserved bits, values,
capabilities, limits and inhibition, and execute last; only execution can
produce bus progress.

| Step | Condition | Result |
| ---: | --- | --- |
| 1 | `seq` is zero, the channel is resetting, or the channel was resetting at any time during the transfer | Discard: no response, no ID record |
| 2 | Another request active (validating, executing or awaiting delivery of its response) | Discard: no response, no ID record |
| 3 | [`epoch`](#transaction-ids) differs from the channel's `reset_epoch` | STALE_EPOCH; preserve last completed ID |
| 4 | `id` equals the [last completed ID](#transaction-ids) | DUPLICATE; preserve last completed ID |

A complete report that passes step 2 is **accepted for correlation**. It receives
exactly one primary response, including when step 3 or 4 rejects it;
see the [state machine](#per-channel-state-machine).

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
| `0x13 BUS_TIMEOUT` | Clock-stretch limit or abort cutoff reached, or aborted for [USB suspend](#usb-reset-and-disconnect) |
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
| `0x01..0x08`, `0x0a` | Rejected before execution; it generated no bus activity | Zero counts, empty body |
| `0x10..0x14` | Entered execution and stopped with a bus or controller error; cleanup was safe | [Progress counts](#progress-counts), empty body |
| `0x15 INTERNAL` | Completion unknown: execution, or a device fault before it, left the controller in an unsafe state | Zero counts, empty body |
| `0x00 OK` | Completed entirely | Exact success body |

* **CONTROLLER_INHIBITED** says nothing about earlier operations or the
  physical bus. It changes no controller or bus state, clock, reset epoch,
  or diagnostic value. Normal request-correlation state, including the
  last completed ID, is still maintained as described in
  [request acceptance](#request-acceptance).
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
* **Response-count invariants.** Every known progress count MUST be
  within the corresponding request count: I²C `write_count <= w`,
  `read_count <= r`, and SPI `count <= n`. An unused I²C direction
  MUST report its count as zero: `w == 0` implies `write_count == 0`,
  and `r == 0` implies `read_count == 0`.
* On an I²C combined write-read (`w > 0`, `r > 0`), `read_count` MUST
  be zero until the complete write phase is confirmed. It MUST therefore
  be zero whenever `write_count != w`, including when
  `write_count == 0xffff`.
  When a confirmed read phase begins or a confirmed read count is
  reported, it establishes that the complete write phase has completed
  successfully; the response MUST report `write_count == w`, not an
  unknown or partial write count.
* `ADDRESS_NACK` MUST report `read_count == 0`. It reports
  `write_count == 0` if the first address phase NACKed, or
  `write_count == w` if the read address after repeated START NACKed.
* `DATA_NACK` requires `w > 0`, `read_count == 0`, and
  `write_count < w` unless `write_count == 0xffff`. No partial read data
  is present.
* `0xffff` is a sentinel unknown count, not a maximum progress value.
  It MUST be used only for a count that the operation uses and whose value
  cannot be established. It MUST NOT be used for a status other than
  `0x10..0x14`, and it MUST NOT replace a count that remains known.
  A response MUST NOT combine `0xffff` with partial read data.
* The I²C write count covers only payload bytes in `data`; address
  phases are never counted. An ADDRESS_NACK on the first address phase
  therefore reports counts 0 and 0. An ADDRESS_NACK on the address-read
  after Sr reports the full `write_count` already written and
  `read_count` zero. For example, a write-read with `write_count` 1 whose
  read address is NACKed returns ADDRESS_NACK with counts 1 and 0. The
  counts alone do not show whether a write-only transfer failed at the
  address or at its first payload byte; the status does.
* No partial read data is returned.
* ARBITRATION_LOST uses the same rules. Arbitration loss never generates
  STOP; releasing the controller drive is the required cleanup action.

### Per-channel state machine

Each channel runs this state machine independently. It applies to channel
commands; Feature reports do not change it, except a channel reset.

Each accepted request MUST produce exactly one primary response unless a
channel reset, USB reset or disconnect supersedes it before delivery,
or an endpoint halt interrupts its multi-packet delivery as described
below. A discarded request produces no response, and the device sends no
other Input report on the channel.

| State | Event | Required action and next state |
| --- | --- | --- |
| Any | Output report discarded by [request acceptance](#request-acceptance) | No response, ID record or state change |
| Idle | Output report accepted | Validate |
| Validate | Request | Apply the family's request-processing table; Respond on error; otherwise Execute |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
| Respond | Primary operation response delivered to the USB host | Release primary response state and return to Idle |
| Respond | Complete logical Input report interrupted before delivery | Withdraw the uncompleted transfer; hold channel in Respond and require a channel reset before new work |
| Any | [Channel reset](#channel-reset) accepted | Publish state 2, discard queued Output reports; enter Resetting |
| Resetting | Reset procedure finished | Publish the new `reset_epoch` and state 0 or 1; Idle with no response |
| Any | USB reset, configuration change, non-stalled `SET_INTERFACE`, or detach with VBUS loss sensed | Abort, invalidate pending work and reports, and initialize; see [USB reset and disconnect](#usb-reset-and-disconnect) |
| Any | Power loss | All state lost; initialize at power-up |

* Because the OUT endpoint is shared, the device MUST NOT withhold or
  stall it because one channel is busy. It MUST NOT replace the current
  result, queue another command or dispatch it in parallel on that
  channel.
* Hold a pending response until delivered or reset; do not abandon it on
  an execution timeout.
* **Delivery before the next request.** The device recognises delivery of
  a response before it evaluates a later request, as
  [request acceptance](#request-acceptance) requires.
* **Interrupted delivery.** A partial interrupt-IN transfer is not a
  delivered response. The channel remains in Respond and MUST NOT release
  the primary response or execute later work. The host treats the operation
  as unknown and requires a channel reset before resubmitting. The reset
  clears the response state and starts a new epoch.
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

Reset is intentionally broad in 0.1: a host cannot distinguish a logical
transaction cancellation from physical recovery, and using one observable
operation avoids ambiguous combinations of `epoch`, controller state,
ID history and response state. It is not a promise that the physical bus
is idle or that an aborted target operation had no effect. Implementations
may perform only controller work required to satisfy the postconditions,
but they MUST expose all postconditions atomically to the host.

`reset_epoch` in INFO is 0 after device initialization, including USB
reset or reconnect, and increments by one, without wrapping, each time a
channel reset completes. It is only compared for equality with the
generation carried by a request.

**Request.** Write `reset` 1 as a
[channel Feature write](#channel-feature-writes); see the
[reset example](../docs/wire-examples.md#read-register-0x10-on-i²c-0-address-0x50).

**Device.** Accept a reset in every channel state, including busy,
inhibited and resetting, except on
[epoch exhaustion](#transaction-ids). Complete the control request promptly, without
waiting for the steps below or blocking in a USB callback; completion
means only that the reset was accepted. At acceptance:

1. Publish `controller_state` 2 (resetting).
2. Discard every Output report for this channel received before the reset
   was accepted, whether executing, queued or buffered. A transfer still
   in progress for this channel is received to its end and then discarded
   by [request acceptance](#request-acceptance), even if the reset has
   completed by then.

Then, asynchronously:

3. Abort any executing request as at the [abort cutoff](#deadlines). On
   I²C attempt STOP if still in control, never after arbitration loss; on
   SPI apply the [SPI abort sequence](openhidbus-device.md#spi-abort-sequence).
4. Discard any undelivered response and arm no new Input report for work
   accepted before the reset. Withdraw any Input report for this channel
   that has not begun transmission where the USB stack allows it. A
   report whose transmission has begun MUST finish without interleaving
   another report. An old report that cannot be withdrawn may be delivered
   as [stale](#transaction-ids) and never delays steps 5 to 7. A late
   completion of an old report MUST NOT release or change the state of a
   response belonging to a later generation.
5. Clear the channel's transaction-ID history.
6. Reinitialize the controller, with
   every SPI select inactive, and restore and verify the committed clock.
   A reset never changes the clock.
7. When steps 3 to 6 are complete, increment `reset_epoch` and publish
   `controller_state` 0 if the family's safe-resume conditions hold,
   otherwise 1, in one atomic update. The channel is then Idle.

**OUT FIFO reset fence.** Before Step 7 publishes the Idle state, the
device MUST inspect every complete Output transfer and unfinished Output
assembly that its USB controller has already received and that overlaps
the reset. It MUST mark each such assembly as reset-overlapping and
discard it before publishing the new epoch. Software MUST NOT publish
the new `reset_epoch` and operational state while an overlapping assembly
can still reach the channel state machine later. The implementation may
use FIFO accounting, a USB-stack drain barrier or an equivalent
mechanism. Callback order alone is not sufficient. A packet that arrives
after the reset is complete is handled normally unless it belongs to a
transfer that began during the reset; [request acceptance](#request-acceptance)
then discards it because the channel was resetting during the transfer.

**Timing.** Steps 3 to 7, including atomic epoch and state publication,
finish within `operation_ms` of the accepted reset write that started
the reset, regardless of USB delivery; a joining reset never extends it.
Meanwhile the channel stays in state 2 and
sibling channels are unaffected; see
[channel reset execution](openhidbus-device.md#channel-reset-execution).
A device MUST size `operation_ms` so that this holds. A reset whose
cleanup fails still completes, leaving the channel inhibited. USB suspend
may exclude suspended time from this elapsed-time bound as stated in
[USB reset and disconnect](#usb-reset-and-disconnect); active reset, abort and cleanup work before or after
suspend must still preserve the published reset postconditions.

**Overlapping resets.** A reset accepted while the channel is resetting
joins the reset in progress and changes nothing: the abort, discards and
cleanup already under way cover it, and `reset_epoch` still increments
once.

**Limits.** A reset MUST NOT generate bus traffic other than the step-3
I²C STOP or SPI abort sequence, and MUST NOT change another channel's
bus or controller state. It
does not undo or reveal the bus effects of an aborted or lost transfer,
prove that the physical bus is idle or free a target holding SDA low,
which 0.1 leaves to a power cycle. An aborted
transfer has unknown completion; never replay it automatically.

**Generation fence.** A completed reset is a generation fence for
device-side accepted channel work: no request accepted before the reset
remains outstanding, no response for that work remains usable, and no
old `id` remains in the transaction-ID history. The device MUST publish
the new epoch and state as one transition. A channel reset does not
end a USB transfer, cancel host-side queued I/O or drain host Input
queues; hosts handle those separately, as in
[abandoned Output](#abandoned-output). A host's cached clock is not part of this fence;
a reset does not change the committed clock.

### Independent channels

* Channels MUST maintain separate request, response and controller state,
  transaction-ID history and deadlines.
* A device MUST permit simultaneous bus execution on independent
  controllers; it MUST NOT serialize their bus-active intervals solely
  because of OHBP. Complete reports from different channels may
  alternate, but USB packets belonging to different logical reports MUST
  NOT be interleaved on the same endpoint.
* **Delivery is shared.** Independence covers execution, not delivery:
  every channel's Input reports leave through the one interrupt IN
  endpoint. The device MUST use a bounded round-robin or equivalent
  fair schedule. A response becomes ready when its complete contents are
  final and the report is eligible for scheduling, independent of when
  endpoint space or host polling becomes available. Once a channel is
  ready, no other channel MAY be selected more than once before that
  channel is selected. A channel with no ready report does not delay
  service. A transfer that has already started completes before another
  channel can be selected. If the host stops reading, delivery stalls for
  all channels; hosts keep reading, as
  [ownership and concurrency](openhidbus-host.md#ownership-and-concurrency)
  requires.
  Fair scheduling is measured in complete logical reports, not bytes or
  endpoint packets. A channel with `R_i > 64` MUST consume only the
  endpoint packet capacity needed for its report; it MUST NOT serialize
  sibling bus execution, pause a reset or extend that sibling's deadline.
  The device MUST NOT arm a partial Input report. An incomplete response
  MUST remain unsent; a complete report MUST be delivered whole and
  MUST NOT be combined with a response from another channel.
  Large reports MUST NOT receive priority solely because they require
  more USB packets.
* Expose one channel per independent physical bus, not aliases for the
  same wires. For mutually exclusive pin mappings, expose only the active
  configuration until re-enumeration.
* No synchronized starts, cross-channel ordering or atomicity are
  promised.
* Multiple I²C target addresses or SPI chip selects on one controller use
  that same channel and are serialized; OHBP does not promise concurrent
  transactions on one controller.

**Informative delivery estimate.** For planning only, estimate packet
opportunities ahead of a ready report as:

```text
remaining packet opportunities in the already-started report
+ sum(packet opportunities for each competing ready report selected first)
```

Once a channel is ready, fairness permits each other ready channel at
most one selection before it. With 64-byte endpoint packets, a report
`j` uses at least `ceil(R_j / 64)` packet opportunities; include any
transfer-termination packet required by the USB/HID stack in use. This
is not a latency guarantee: host polling, USB retries, scheduling,
suspend and the currently in-flight report add delay. The protocol
provides report-selection fairness, not a finite end-to-end delivery
deadline.

Large reports consume the corresponding number of interrupt-IN packet
opportunities and may delay sibling reports according to the fairness
rule. The protocol provides no aggregate throughput guarantee, and an
adapter MUST NOT advertise a payload size merely to imply throughput.

**Delivery observability.** `ready` means that a complete final response
exists and is eligible for endpoint scheduling. `delivered` means that
the endpoint transfer is observed complete by the device. The protocol
does not name a polling interval or callback implementation. A host or
USB stack that cannot observe a partial interrupt-IN transfer as a
withdrawable logical response MUST NOT claim OHBP Input transport
support for that report size.

### Deadlines

**Execution.** `operation_ms` bounds execution from the end of the Output
transfer to result ready, including validation, worst-case I²C
acquisition, abort and cleanup. USB delivery and host latency lie
outside it.

* The device MUST determine an abort cutoff early enough to reserve
  worst-case abort, cleanup and result preparation within that budget.
* Host cancellation or a transport timeout does not cancel, delay or
  roll back the submitted operation. Feature writes are serialized at the
  control endpoint. The device MUST process each Feature SET/GET operation
  in control-request order and MUST NOT defer an accepted clock write into
  a later asynchronous action. Device control-request order does not prove
  that an earlier host-side write is no longer queued. Before relying on
  a later Feature request, including a reset, the host MUST establish that
  each earlier write completed or can no longer reach the device or commit,
  as in [Feature write ordering](openhidbus-host.md#feature-write-ordering).
  A successful INFO read may then confirm the resulting clock; a control
  timeout does not prove rejection. If the host cannot establish this
  ordering, it MUST keep the channel out of use; an unfenced reset is not
  a remedy. A reset
  control request that completes means only that reset work was accepted;
  the reset procedure establishes completion through published state and
  epoch. No dependent operation is allowed until the resulting state is
  known.
* A transport timeout does not by itself give permission to reuse or
  retransmit an operation `id`.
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
* `R_i` is descriptor configuration, not session state. A USB reset or
  reconnect MUST NOT change `R_i` unless the re-enumerated descriptor
  deliberately changes configuration. After re-enumeration, the host MUST
  rediscover and validate every `R_i`; a cached size MUST NOT be used.

**Interface change.** The OHBP interface has only alternate setting 0. The
device MUST either stall `SET_INTERFACE` for it or handle the request as a
configuration change limited to OHBP. A host that issues it MUST treat the
USB session as ended.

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

**Suspend.** USB suspend and resume change no OHBP state and end no
transfer.

* A device whose suspend power budget allows it finishes executing work
  within `operation_ms`. Any other device MUST abort that work before it
  reduces power, exactly as at the [abort cutoff](#deadlines), so that the
  bus is left safe and the result is BUS_TIMEOUT, or BUS_BUSY or INTERNAL
  where the cutoff rules give those. A bus-powered device normally needs
  this: USB 2.0 §7.1.7.6 allows it only 10 ms of bus inactivity before it
  draws suspend current.
* A reset in progress completes before power is reduced or continues
  after resume. If bus abort work is still running, it MUST finish the
  abort and safe cleanup, including I²C STOP or SPI CS deassertion,
  before power is reduced. Reinitialization may continue after resume,
  but it may not publish state 0 or 1 or increment `reset_epoch` until
  the reset cleanup is complete. Its `operation_ms` bound excludes the
  suspended time.
* The response is held and sent after resume, or discarded if a USB reset
  ends the suspend.
* A device that loses OHBP state while suspended MUST make the host see a
  new USB session, for example by disconnecting and reconnecting, before
  it accepts another OHBP request.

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

Each data report is one HID report of exactly `R_i` bytes, including its
report ID, sent as one interrupt transfer. Neither the length of a host
API buffer nor a single USB packet defines a report.

#### Transfer end

The end of a transfer is visible to the receiver because of the
[size rule](#channel-size-invariant):

| Interface | Permitted sizes | A transfer ends with |
| --- | --- | --- |
| `L` at most 64 | Any within the bounds | Every nonempty packet |
| `L` above 64 | No `R_i` is a multiple of 64 | The first packet shorter than 64 bytes, including an empty one |

No report needs a zero-length packet in either direction. A device sends
none on the interrupt endpoints and ignores an empty packet received when
no transfer is in progress.

The size rule exists because a host may post one read sized for the
longest Input report. A 64-byte response on an adapter with a 271-byte
channel would leave that read unfinished, and the next response could be
appended to it. The same response at 63 bytes ends in a short packet and
completes the read.

#### Output transfers

The device examines an Output transfer only when it ends, and stops at
the first row that applies:

| Step | Condition | Action |
| ---: | --- | --- |
| 1 | The first byte is not the data report ID of an advertised channel | Discard |
| 2 | `L <= 64` and the length is not `R_i`; or `L > 64` and the length is neither `R_i` nor `L` | Discard |
| 3 | Any byte after the first `R_i` is nonzero | Discard |
| 4 | Otherwise | The first `R_i` bytes are the complete report; continue with [request acceptance](#request-acceptance) |

* **Evaluate at transfer end.** The device MUST NOT finish or re-frame
  an assembly merely because a full 64-byte packet arrived, a report
  would exceed `L`, or a byte after `R_i` was nonzero. When `L > 64`,
  it consumes full packets until the terminating packet shorter than 64
  bytes arrives. It applies the table once, after that termination.
  When `L <= 64`, every nonempty packet is already a separate transfer;
  no end rule merges a later packet into a report.
* Discarding causes no response, bus activity, ID record or state change,
  and does not halt the endpoint. The next packet starts a new transfer.
* Step 3 accepts zero bytes after the report because some host APIs
  require a buffer as long as the longest report and may send all of it.
  Those bytes are not part of the report. A device needs to store only
  `R_i` bytes and can check the rest as they arrive.
* A device MUST NOT end a transfer because time has passed: a slow
  transfer and an abandoned one look the same.

#### Input transfers

* A device sends exactly `R_i` bytes, without padding, and arms a report
  only when it is complete.
* All packets of one report are sent before the first packet of another.
  A channel reset does not cut short a report that has started.
* **Abandoned Input.** A host that receives a partial, orphaned or
  incomplete logical report MUST discard it. The host MUST NOT infer an
  I²C/SPI status, response counts or an operation result from the bytes
  received. If the partial report was for a channel with accepted work,
  the host MUST treat the operation as uncertain and follow channel-reset
  recovery before submitting another request on that channel. A host that
  cannot return complete logical reports separately MUST reject the
  interface for every advertised size.

#### Abandoned Output

This applies only when `L` is above 64. Otherwise every report is one
packet, which either arrives or does not.

The interface owner is responsible for this sequence. A discovery-only
host that performs no Output need not execute it. A host that intends to
submit any Output through an interface for which `L > 64` MUST execute
the sequence before its first Output, regardless of whether the host can
use every channel or only a subset of channels. Channel-size support does
not remove shared-OUT assembly on the interface.

In a brokered single-process design, the process that opens the USB
interface owns the sequence and performs it once before any client Output.
Later channel handoff resets that channel normally; it does not reset
sibling channels or send a second flush unless an unconfirmed Output
write on that channel left the interface uncertain.

A cancelled or failed host write, or a host process that ends during one,
can leave the device holding full packets of an unfinished transfer. The
next Output would be appended to it. The host MUST therefore have at most
one Output submission in flight on the interface, and submit the next only
after the backend confirms that the previous one was completely sent.
Channels still execute concurrently.

The host MUST also perform this sequence before any other Output on the
interface:

* after acquiring the interface, for every channel;
* after an Output submission that the backend did not confirm as
  completely sent, for the channel it addressed.

1. Stop all Output submissions on the interface, and ensure that no
   earlier one can still reach the device.
2. [Reset](#channel-reset) the channel, or every channel, and wait for
   completion.
3. Submit one **flush**: a data report for any channel the host can send
   to, with every byte after the report ID zero. Wait until the backend confirms
   that it was completely sent.

The reset makes the device discard the unfinished transfer, and the flush
supplies its end. If nothing was unfinished, the flush is discarded on its
own because its `seq` is zero. It never causes a response.

Both steps are required. Without the reset, the unfinished bytes and the
next report could together form a valid report with a corrupted payload.
Without the flush, the next request would be lost. If the sequence cannot
be completed, the host MUST NOT submit further Output in this USB session.
[Shared OUT recovery](openhidbus-host.md#shared-out-recovery) covers how
hosts bound and report this.

#### Endpoint halt

* A device MUST NOT halt an interrupt endpoint because of report content,
  length or a framing violation. A halt is for an unrecoverable endpoint,
  DMA or packet-loss fault reported by the USB controller, never to
  signal a malformed OHBP report.
* OUT: `CLEAR_FEATURE(ENDPOINT_HALT)` changes no channel or epoch state.
  The device drops every unfinished Output assembly. The next packet
  starts a new transfer. A host that issued an Output write concurrently
  MUST treat it as not completely sent and use abandoned-Output recovery.
* IN: `CLEAR_FEATURE(ENDPOINT_HALT)` changes no channel or epoch state.
  It does not re-arm a pre-reset or otherwise superseded report.
  An endpoint halt does not replay or restart a response: if an interrupt
  IN transfer containing part of a multi-packet report is interrupted,
  the device MUST withdraw the partial logical response and MUST NOT
  re-arm it in parts, from a second packet offset or as a copy of the
  already started bytes. The affected operation remains subject to
  [unknown-completion and recovery](openhidbus-host.md#unknown-completion-and-recovery);
  a host MUST NOT infer its bus result from transport interruption.
  A host MUST cancel every in-flight IN read before clearing a halt,
  reset the affected channel or establish that the channel has never
  accepted work whose result is needed, and only then issue a fresh read
  for any current response. If the endpoint was not halted and an IN read
  is already pending, `CLEAR_FEATURE` has no re-transmission effect;
  hosts MUST NOT assume a second copy or a report restart.

  **Halt recovery decision table.**

  | Situation | Device state | Required host action |
  | --- | --- | --- |
  | No accepted work for the channel | Idle | Cancel stale reads, clear halt, and issue a fresh read |
  | Complete response delivered before halt | Idle | No bus recovery; the response may be correlated normally |
  | Complete response interrupted before delivery | Respond | Channel reset; do not submit a new request until reset completion |
  | Partial Output assembly interrupted | Shared OUT assembly must be recovered | Follow [abandoned Output](#abandoned-output) before new Output |
  | USB session reset or reconnection observed | Session reinitialization | Rediscover, validate INFO and channel sizes, then reset epochs before use |

OHBP 0.1 has no separate interrupt-transport or endpoint-halt status.
Transport interruption is recovered outside the I²C/SPI result table.
The host MUST treat an affected operation as unknown unless it has
independent evidence that no bus execution occurred. A device MUST NOT
map a partial Input transfer to `INTERNAL`, `BUS_ERROR`, `BUS_TIMEOUT`,
or another I²C/SPI status.

**Partial IN observability.** A response is *delivered* only when the
endpoint reports completion of the complete logical report of exactly
`R_i` bytes. For `R_i > 64`, this is a complete interrupt transfer that
has ended through the [report-framing](#report-framing) rule, not merely
the successful delivery of every available packet. For `R_i <= 64`, it
is a completed `R_i`-byte interrupt transfer. Cancellation, a host
read cancellation, endpoint halt, a short or missing completion, or
loss of the logical transfer end means that the report was not delivered.
If transfer delivery is interrupted, the channel remains in Respond.
The host treats the operation as unknown and resets the channel before
reuse. Transfer-cancellation evidence must be derived from the USB
controller or stack, not inferred from elapsed time or an empty or partial
host buffer.

#### Host backends

A host MUST use a backend shown to:

* when `L <= 64`, send exactly `R_i` bytes as one transfer;
* when `L > 64`, send exactly `R_i` bytes or exactly `L` bytes, with
  bytes after `R_i` zero, as one transfer; no intermediate length is
  valid. This is the complete host-to-device transfer-length rule,
  overriding the capacity of an API buffer or an intermediate USB packet
  count. The `R_i` length and the `L` length are two transfer shapes;
  there is no permitted third shape. If `L > 64`, the device MUST receive
  an actual transfer end at a packet shorter than 64 bytes. Padding to an
  intermediate multiple of 64 bytes, for example 320 bytes, does not end
  the transfer and is not supported. The backend MUST expose or guarantee
  transfer termination, not merely report a write as complete.
* report a submission that was not completely sent as failed;
* return each Input report whole and separately, so that its ID and first
  `R_i` bytes can be read. Any further bytes in the API buffer are
  ignored;
* never deliver an Input report from an earlier USB session.

**Backend conformance matrix.** The following evidence is required for
an implementation to claim a transport shape:

| Shape | Required backend evidence |
| --- | --- |
| `L <= 64` Output | Submission confirms exactly `R_i` bytes sent, or the submission is reported failed |
| `L > 64` Output | Submission confirms exactly `R_i` or exactly `L` bytes sent and establishes the terminating short packet |
| Interrupt IN | Return each complete logical `R_i`-byte report separately and exactly once |
| Cancelled Output | Explicit failed/incomplete submission state, never successful completion |
| Cancelled or halted IN | Channel remains in Respond; the host returns no bus result and resets before reuse |
| Earlier USB session | No Input report from the previous session is exposed |

Evidence for one operating system, backend version, endpoint descriptor
or set of report sizes does not establish support for another. A backend
that cannot provide the required evidence MUST reject the affected
channel or interface instead of claiming successful transfer delivery.

### Report descriptor

The descriptor MUST declare Feature report `0x01` and, for each advertised
channel, exactly the reports in the
[allocation](#report-id-allocation).

* The descriptor's Report Count counts **data bytes excluding the ID** for
  Report Size 8.
* Output data reports travel only through interrupt OUT and Input data
  reports only through interrupt IN. The device MUST stall every
  `GET_REPORT` or `SET_REPORT` control request whose report type in
  `wValue` is not Feature (`0x03`), including Input, Output, reserved
  report types and `SET_REPORT(Input)`. Such a transfer MUST NOT enter
  the data-report state machine. Stalling `GET_REPORT(Input)` deliberately departs from
  HID 1.11 §7.2.1, which expects every device to answer it: a control read
  could otherwise consume or duplicate a response. Compliance tests may
  report this.
  This stall behavior is an explicit 0.1 profile requirement, not a
  recommendation or OS-specific workaround. An OHBP host MUST treat it
  as the required class-control behavior for an OHBP interface.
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

Channel-specific sizes require changing the Report Count for only that
channel pair. The following complete report-item fragment includes Device
Identity, two I²C channels of 271 and 63 bytes and one 1023-byte SPI
channel; no size is a multiple of 64. The surrounding
collection and global items are as shown above. Global Logical Minimum
and Maximum remain 0 and 255, and the Report Size remains 8 bits. Each
Feature report explicitly resets Report Count to 63.

```text
85 01 09 04 95 3f b1 02       Device Identity, 63 data bytes
85 20 09 05 95 3f b1 02       I²C 0 INFO, 63 data bytes
85 21 09 02 96 0e 01 91 02   I²C 0 request, 270 data bytes, R_i 271
      09 03 96 0e 01 81 02   I²C 0 response, 270 data bytes, R_i 271
85 22 09 05 95 3f b1 02       I²C 1 INFO, 63 data bytes
85 23 09 02 95 3e 91 02      I²C 1 request, 62 data bytes, R_i 63
      09 03 95 3e 81 02      I²C 1 response, 62 data bytes, R_i 63
85 40 09 06 95 3f b1 02       SPI 0 INFO, 63 data bytes
85 41 09 02 96 fe 03 91 02   SPI 0 request, 1022 data bytes, R_i 1023
      09 03 96 fe 03 81 02   SPI 0 response, 1022 data bytes, R_i 1023
```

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

Every data-report pair has a firmware-selected size `R_i`, including the
one-byte report ID, read from the [report descriptor](#report-descriptor).
The same `R_i` is used for the paired Output and Input reports. It is
local to I²C or SPI channel `i`; sibling channels MAY use different sizes.

**Transport profiles.** The following profiles are descriptive transport
classes, not additional USB interface types or different protocol
versions:

* **Baseline transport:** every data-report `R_i` is at most 64 bytes.
  This profile has no multi-packet data-report assembly. Each report fits
  in one interrupt transfer, so an adapter using 63-byte or 64-byte reports
  has no abandoned-Output flush.
* **Advanced transport:** at least one data-report `R_i` exceeds 64.
  It MUST follow the [channel-size invariant](#channel-size-invariant),
  including the no-multiple-of-64 rule, and MUST implement the shared
  OUT assembly and recovery rules in this document.

The transport profile is fixed for the descriptor being used; it is not
negotiated or selected in a data report. Firmware MUST advertise the
actual report sizes. A host MUST qualify a backend using the actual
descriptor and all advertised sizes, not only the profile name.

* **Host support tiers.** Every host MUST be able to receive and
  demultiplex every permitted Input size, because all channels share one
  IN endpoint. For Output:
  * a **baseline host** MUST support every permitted `R_i` up to 64 and
    MAY reject larger channels locally;
  * a **full-size host** MUST support every permitted `R_i`.

  A host that cannot use a size reports it locally, under the
  [backend rules](#host-backends). It MUST NOT truncate the report or
  substitute another size.
* **Interoperability baseline.** An adapter whose channels all use
  `R_i = 64` has the widest host support: every report is one packet.
  Every conforming host SHOULD be tested with it.
* **Firmware choice.** A device chooses each `R_i` for its buffers and
  controllers, within the [invariant](#channel-size-invariant). `R_i`
  MUST NOT change across a channel reset or suspend. It changes only when
  the device enumerates with a different descriptor.
* **Discovery.** Before the first clock write, channel reset or data
  report, hosts MUST derive every `R_i` from the paired descriptor
  reports and check the invariant and INFO `report_size`. They MUST NOT
  infer `R_i` from the endpoint packet size, the baseline, another channel
  or the INFO payload limits.
* A **descriptor conflict** is fatal for the entire interface:
  * missing, ambiguous or incomplete descriptor evidence;
  * different Output and Input Report Counts for one channel;
  * an `R_i` that violates the bounds or the size rule;
  * a wrong usage, or a report ID not paired as this profile defines;
  * a Report Size other than 8, or constant padding fields in a report.
* An **INFO conflict** is fatal for that channel:
  * `report_size` differing from the descriptor-derived `R_i`;
  * a payload limit above the invariant;
  * any other INFO that is invalid under the family or shared discovery
    rules.

**Discovery and recovery eligibility are separate.**
Descriptor validity and the ability to receive an Input size determine
interface eligibility. INFO validity determines whether an individual
channel is eligible for use. A host MUST NOT infer that all channels are
eligible because discovery succeeded for only some of them.

For `L > 64`, successful interface discovery and abandoned-Output
recovery require one owner to establish the full shared OUT state. If
mandatory recovery cannot complete because a channel's state or INFO
cannot be used safely, the host MUST reject Output for the entire
interface for the USB session. The host may still perform
descriptor-only operations or a discovery-only read where supported,
but it MUST NOT submit an Output report while this interface-wide
recovery condition is unresolved.

### Channel-size invariant

This invariant is the authority for report-size arithmetic. Hosts check it
during discovery; other sections only summarize it.

```text
R_i = 1 report ID + descriptor Report Count
Output Report Count = Input Report Count
INFO report_size = R_i
I²C: 14 <= R_i <= 1023, max_write <= R_i - 13, max_read <= R_i - 13
SPI: 12 <= R_i <= 1023, max_exchange <= R_i - 11
```

The lower bounds hold the fixed header and one payload byte.

**Size rule.** If any `R_i` on the interface exceeds 64, no `R_i` on the
interface, including those of 64 bytes, may be a multiple of 64. A channel
that would use 64 bytes uses 63 on such an adapter. The rule makes the
[transfer end](#transfer-end) visible and is why the upper bound is 1023.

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
  A process that ends during a multi-packet Output can cost the next
  writer a request unless that writer follows
  [abandoned Output](#abandoned-output); it cannot disable the endpoint.
  Bus execution and channel resets still meet their deadlines, and the
  effect is confined to that adapter.

## Conformance coverage

Every normative rule MUST have at least one conformance vector before a
minor is frozen. Vector naming and the report-visible groups are defined
in [OHBP conformance coverage](openhidbus-conformance.md); host and
device groups are in their references. Vectors run against fakes;
hardware runs are separate evidence and never substitute for them.

**Freeze gate.** A minor MUST NOT be frozen until it passes the
[freeze gate](openhidbus-conformance.md#freeze-gate), which includes the
[Windows HIDClass gate](openhidbus-conformance.md#windows-hidclass-gate)
for 0.1. An unsupported or ambiguous result must be resolved; it is never
recorded as compatibility.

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
vectors. If the family changes descriptor-wide framing, shared endpoint
recovery or interface selection, the change requires a major or an
explicitly incompatible profile, as stated in
[compatible minor scope](#layout-extension-policy). It never repurposes existing report IDs, feature bits or
command codes. The [extension guide](../docs/extending.md) describes the
process. Open design questions and mandatory freeze gates are tracked
separately in [open questions](../docs/open-questions.md) and
[Conformance coverage](#conformance-coverage). Every mandatory freeze
gate MUST pass before 0.1 is frozen.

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
