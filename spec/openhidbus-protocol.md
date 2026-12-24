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
7. [Rules for all channels](#rules-for-all-channels)
8. [USB HID binding](#usb-hid-binding)
9. [Wire examples](#wire-examples)
10. [Extending OHBP](#extending-ohbp),
    [host library API profiles](#host-library-api-profiles),
    [open design questions](#open-design-questions) and
    [specification ownership](#specification-and-ownership)

## Overview

* An adapter exposes **one OHBP HID interface**.
* Feature report `0x01`, the [Device Identity report](#device-identity-report-0x01),
  describes the adapter: protocol version, identity and channel counts.
* Each I²C or SPI controller is a **channel**. A channel owns a pair of
  report IDs: an even Feature ID and an odd data ID. The data ID carries
  requests as Output reports and responses as Input reports; the HID
  report type, not the ID, gives the direction.
* The I²C target address or SPI chip select travels inside the request,
  never in the report ID.
* An I²C request is one transaction with at most one write phase and one
  read phase. Multi-segment sequences, SMBus block reads and PEC are
  outside this profile.
* An SPI request is one full-duplex exchange framed by one chip select.
* Each channel handles one request at a time. Independent channels run
  concurrently.

| Family | Feature report | Data report | Request format |
| --- | --- | --- | --- |
| I²C | INFO, clock setting and channel reset | One report per request or response | [I²C data report](#i²c-data-report) |
| SPI | INFO, clock ceiling and channel reset | One report per request or response | [SPI data report](#spi-data-report) |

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
not add requirements.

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
peripheral on the bus. `R_out` and `R_in` are the Output and Input report
sizes including the report ID; `R` means the size for the direction in
question.

## Report ID allocation

| Report ID | Name | Type | Direction / access | Size including ID | Purpose |
| --- | --- | --- | --- | --- | --- |
| `0x00` | None | None | None | None | Unused; every OHBP report is numbered |
| `0x01` | [Device Identity report](#device-identity-report-0x01) | Feature | Device to host, control endpoint; read-only | 64 bytes | Protocol version, adapter identity, firmware and channel counts |
| `0x02..0x1F` | Reserved | None | None | None | Future adapter-wide reports |
| `0x20 + 2i` | [I²C INFO](#i²c-info-capabilities) | Feature | Control endpoint; read, and write for the [clock setting](#i²c-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of I²C channel `i` |
| `0x21 + 2i` | [I²C data](#i²c-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R_out`, `R_in` | One complete request (Output) or response (Input) for I²C channel `i`; never fragmented |
| `0x30..0x3F` | Reserved | None | None | None | Rest of the I²C block |
| `0x40 + 2i` | [SPI INFO](#spi-info-capabilities) | Feature | Control endpoint; read, and write for the [clock ceiling](#spi-channel-configuration) or a [channel reset](#channel-reset) | 64 bytes | Capabilities, limits, clock and controller state of SPI channel `i` |
| `0x41 + 2i` | [SPI data](#spi-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R_out`, `R_in` | One complete request (Output) or response (Input) for SPI channel `i`; never fragmented |
| `0x50..0x5F` | Reserved | None | None | None | Rest of the SPI block |
| `0x60..0xFF` | Reserved | None | None | None | Future channel families and revisions |

* `i` is the zero-based channel number within its family, `0..7`.
* Each family owns a 32-ID block aligned to `0x20`: I²C `0x20..0x3F` and
  SPI `0x40..0x5F`. This profile uses the first 16 IDs of each block; the
  rest stay reserved for that family.
* The even ID of a pair is the channel's Feature report and the odd ID is
  its data report. Feature and data reports never share an ID.
* The data ID is declared once as an Output report (requests) and once as
  an Input report (responses).
* Only channels advertised by the
  [Device Identity report](#device-identity-report-0x01) exist: I²C `i`
  below `i2c_count` and SPI `i` below `spi_count`. A device MUST NOT
  declare other report IDs, and hosts MUST NOT use them.
* Every Output report has one size `R_out` and every Input report one size
  `R_in`, read from the [report descriptor](#usb-hid-binding). The
  recommended baseline is 64 bytes including the ID in each direction.
  Feature reports always have 63 data bytes after the ID.
* All usages are on HID Usage Page `0xFF00`.

For example, an adapter with two I²C controllers and one SPI controller
declares:

| Channel | Feature | Data (Output and Input) |
| --- | --- | --- |
| Adapter | `0x01` Device Identity | None |
| I²C 0 | `0x20` | `0x21` |
| I²C 1 | `0x22` | `0x23` |
| SPI 0 | `0x40` | `0x41` |

## Device Identity report `0x01`

Read **Feature report `0x01`** with HID `GET_REPORT` to learn the protocol
version, adapter identity, firmware version and the number of channels of
each family. It is a plain Feature report: no command, transaction ID or
fragmentation. Reading it MUST NOT access peripheral buses.

### Device Identity layout

Offsets count from the first of the 63 data bytes; the report ID `0x01`
that precedes them on the wire is transport framing, not a field.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 4 | `product_id` | OpenHIDBus adapter product identifier |
| 4 | 8 | `device_uid` | Adapter unit identifier |
| 12 | 2 | `protocol_version` | Highest supported protocol major, minor |
| 14 | 3 | `firmware_version` | Firmware major, minor, patch |
| 17 | 16 | `mcu_name` | Controller name, informational |
| 33 | 16 | `board_name` | Board name, informational |
| 49 | 1 | `i2c_count` | Number of I²C channels |
| 50 | 1 | `spi_count` | Number of SPI channels |
| 51 | 12 | `reserved` | Zero |

**`product_id`** MUST be ASCII `OHBP` (`4f 48 42 50`) on every adapter. It
identifies the device as an OpenHIDBus adapter, not a vendor product. The
vendor-defined usage `0xFF00:0x0001` is widely shared, so this fixed value
is how hosts distinguish OHBP from unrelated reports. Vendor and model
identification belongs to the USB VID/PID and the manufacturer and product
strings, which require no OHBP registry.

**`device_uid`** is a stable, opaque 8-byte identifier of this adapter
unit, for example a silicon unique ID. All zero means unavailable.

* A longer source identifier MUST be reduced to 8 bytes by a fixed
  implementation-specific method.
* Adapters SHOULD also report it as 16 uppercase hexadecimal characters,
  in transmission order, in their USB serial string.
* It is neither authenticated nor guaranteed globally unique, so hosts
  MUST NOT group or select ambiguous adapters by `device_uid` alone.

**`protocol_version`** is the highest supported protocol version; see
[protocol versions](#protocol-versions). This report's layout is fixed for
a protocol major version.

**`firmware_version`** `01 02 03` denotes 1.2.3; `00 00 00` means
unavailable. It is diagnostic only, never a compatibility or feature test.

**`mcu_name`** and **`board_name`** are free text supplied by the
firmware, for example `RP2040` and `Pico`.

* Printable ASCII (`0x20..0x7E`), terminated by NUL (`0x00`) and
  zero-padded to 16 bytes. A 16-character value has no terminator. All
  zero means unavailable.
* They are informational only. OHBP assigns no values, and hosts MUST NOT
  use them to select features, behaviour or compatibility; capabilities
  come only from channel INFO.

**`i2c_count`** and **`spi_count`** are each 0..8.

* I²C channel `i` uses Feature `0x20 + 2i` and data report `0x21 + 2i`;
  SPI channel `i` uses Feature `0x40 + 2i` and data report `0x41 + 2i`.
* Channel numbers are dense from zero within each family.
* An adapter MAY have zero channels of either family but MUST have at
  least one channel in total.
* The counts and the physical bus behind each channel number MUST stay
  stable across reconnects while the adapter configuration is unchanged.

**Reserved bytes.** Devices MUST send them as zero. Later revisions MAY
assign fields in them but MUST NOT move or redefine fields within the same
protocol major version.

### Reading and validating the Device Identity report

Use class `GET_REPORT` with `bmRequestType=0xA1`, `bRequest=0x01`,
`wValue=0x0301` (Feature, report ID 1), `wIndex` equal to the OHBP
interface number and `wLength=64` (report ID plus 63 data bytes).

Device:

* MUST reject `SET_REPORT` for this read-only report.
* MUST allow reads while bus channels are active, without disrupting them.

Host:

* Bound the read with a finite implementation-specific deadline. A failed,
  short or malformed read MUST fail discovery, not return default
  information.
* Host APIs differ in whether they return the report ID prefix; strip it
  exactly once before decoding.
* Always read all 63 data bytes and decode them according to
  `protocol_version`.
* MUST reject a wrong `product_id` or length, a count above 8, both counts
  zero, or a name byte outside `0x20..0x7E` before its first NUL or
  nonzero after it.
* MUST reject nonzero reserved bytes when `protocol_version` is a version
  the host implements, and MUST ignore them when it is a higher minor
  version of a major version the host implements.
* Where the backend exposes the report descriptor, MUST verify that it
  declares exactly the reports implied by the counts, with the sizes
  defined in the [USB HID binding](#usb-hid-binding).
* MUST validate channel INFO before accessing a channel's bus.
* After reset, disconnect or reconfiguration, rediscover rather than using
  cached counts.

## I²C channels

An I²C channel represents one controller and one physical bus. I²C
channel `i` uses two report IDs:

| Report | ID | Use |
| --- | --- | --- |
| Feature | `0x20 + 2i` | [INFO](#i²c-info-capabilities): capabilities, limits, clock and controller state; write the [clock setting](#i²c-channel-configuration) or a [channel reset](#channel-reset) |
| Output and Input | `0x21 + 2i` | [Data report](#i²c-data-report): one request (Output) and its response (Input) |

### Using an I²C channel

The host serializes operations on a channel; separate channels are
independent. The ordinary flow is:

1. Read the [Device Identity report](#device-identity-report-0x01) and
   check that `i < i2c_count`.
2. Read Feature `0x20 + 2i` (I²C INFO). Check capabilities, limits,
   clock and topology, and note `reset_epoch`.
3. [Reset the channel](#channel-reset) by writing Feature
   `0x20 + 2i`, then read INFO until `reset_epoch` changes and
   `controller_state` is 0.
4. If needed, [write `clock_khz`](#i²c-channel-configuration) and read it
   back.
5. Submit one I2C_TRANSFER and wait for its complete response before the
   next command on this channel.

If anything goes wrong (a timeout, a lost or invalid response, or
inhibition), reset the channel and continue from step 4. Some conditions
cannot be fixed by the host; see [recovery limits](#recovery-limits).

Three distinctions govern the detailed rules below:

* An INFO read is a snapshot, not an ordering barrier.
* A reset returns the channel to Idle but does not check whether the
  physical bus is idle or undo earlier bus effects.
* A transfer that times out or loses its response may have reached the
  target. Never replay it automatically.

Report IDs and command codes are separate namespaces. Commands travel in
the data report and use transaction IDs; INFO and the clock setting use
the Feature report and use neither.

| Access | Request | Success response |
| --- | --- | --- |
| Feature `0x20 + 2i` read | None | [Capabilities, clock and controller state](#i²c-info-capabilities) |
| Feature `0x20 + 2i` write | `clock_khz` at offset 8, other bytes zero | None; [read back](#i²c-channel-configuration) to confirm |
| Feature `0x20 + 2i` write | `reset` 1 at offset 10, other bytes zero | None; [read INFO](#channel-reset) until `reset_epoch` changes |
| Feature `0x20 + 2i` write | `reset` 2 at offset 10, other bytes zero; feature bit 4 and `topology` 1 | As for `reset` 1, with a [bus clear](#bus-clearing) |
| Command `0x15` [I2C_TRANSFER](#i2c_transfer-0x15) | `address`, write bytes in `data`, `write_count`, `read_count` | Echoed `address`, read bytes in `data` |

I2C_TRANSFER is the only I²C command. The SPI command `0x20` returns
UNSUPPORTED on I²C. Former commands `0x01` (SPI INFO), `0x02`, `0x03`
(SET_CONFIG) and `0x10..0x14` (including I2C_SYNC) are unassigned and
return UNKNOWN_COMMAND. Never guess an older layout.

### I²C INFO capabilities

Read Feature report `0x20 + 2i` with HID `GET_REPORT`
(`bmRequestType=0xA1`, `bRequest=0x01`, `wValue=0x0320 + 2i`, for example
`0x0320` for I²C 0, `wIndex` equal to the OHBP interface number,
`wLength=64`). As for the Device Identity report, offsets count from the
first of the 63 data bytes and the host strips the report ID exactly once.
There is no fragmentation or transaction ID. `SET_REPORT` is
defined only for the [clock setting](#i²c-channel-configuration) and the
[channel reset](#channel-reset).

An INFO read MUST NOT touch the bus, consume a pending response, affect ID
history, extend deadlines or wait for a transaction to complete. It is not
a recovery barrier.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `features` | Optional capability bits |
| 1 | 1 | `controller_state` | Whether the channel accepts commands |
| 2 | 2 | `max_write` | Largest write length in bytes |
| 4 | 2 | `max_read` | Largest read length in bytes |
| 6 | 2 | `operation_ms` | Transaction execution budget in milliseconds |
| 8 | 2 | `clock_khz` | Current I²C clock in kHz; writable |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset), or 2 to reset with a [bus clear](#bus-clearing) |
| 11 | 1 | `reset_epoch` | Count of completed channel resets, modulo 256 |
| 12 | 1 | `std_clocks` | Standard clocks the channel always accepts |
| 13 | 1 | `topology` | Bus topology guaranteed by the board |
| 14 | 2 | `stretch_ms` | Clock-stretch limit in milliseconds; 0 means none |
| 16 | 1 | `line_state` | Sampled SDA and SCL levels; diagnostic only |
| 17 | 46 | `reserved` | Zero |

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | Ten-bit addressing |
| 1 | Write-read with repeated START |
| 2 | Address probe |
| 3 | [Monitored multi-master acquisition](#monitored-multi-master-acquisition-optional) |
| 4 | [Bus clear](#bus-clearing) on channel reset |
| 5..7 | Reserved, zero |

Seven-bit addressing, write and read are mandatory. Advertised bits
combine as described in the [shared discovery rules](#discovery-rules-for-both-families):
bits 0 and 2 include ten-bit probing, and bits 0 and 1 include ten-bit
write-read.

**`max_write`** and **`max_read`** are positive and fit one
[data report](#i²c-data-report); see [payload sizing](#i²c-payload-sizing).
A combined transfer uses the two limits independently; their sum is not a
limit. Hosts validate transfers against these two values only. How the
device stores payload is implementation-specific and not reported.

**`operation_ms`** is nonzero: the longest the device spends executing one
transaction, including cleanup.

**`clock_khz`** is the nominal clock of this channel in whole kHz,
1..1000, in effect when the report is read. For example, `90 01` means
400 kHz. The host changes it by [writing the Feature report](#i²c-channel-configuration).

**`controller_state`** is 0 operational, 1 inhibited or 2 resetting;
other values are reserved. See [controller state](#controller-state).

**`reset_epoch`** counts completed [channel resets](#channel-reset).

**`std_clocks`** lists standard rates that a clock write MUST accept
while the channel is Idle and operational. Each listed rate MUST satisfy
the [execution budget](#execution-budget). Rates not listed MAY still be
accepted; a host learns that only by writing them. The current
`clock_khz` need not be listed.

| Bit | Rate |
| ---: | --- |
| 0 | 10 kHz |
| 1 | 100 kHz |
| 2 | 400 kHz |
| 3 | 1000 kHz |
| 4..7 | Reserved, zero |

**`topology`** selects the [acquisition path](#acquiring-the-bus): 0
shared or unknown, 1 single master. Other values are reserved. Value 1
means the adapter is configured to be the only master on this bus, either
by the system integrator for a fixed board or as the documented default
of a general-purpose adapter whose user is responsible for the wiring.
The adapter cannot verify this; a wrong claim is detected only after the
fact, by ARBITRATION_LOST or BUS_BUSY. Hosts MUST show the topology to
users, for example in device information, and SHOULD show it before the
first transfer on a general-purpose adapter.

**`stretch_ms`**, if nonzero, is the longest the device lets a target
hold SCL low continuously before aborting with
[BUS_TIMEOUT](#bus-errors). It MUST NOT exceed `operation_ms`; hosts
reject INFO where it does. Zero means only `operation_ms` bounds
stretching.

* The device MUST NOT abort a continuous low period of at most
  `stretch_ms` and MUST abort one longer than
  `stretch_ms + 1 + stretch_ms / 8` milliseconds (integer division), for
  example 29 ms when `stretch_ms` is 25.
* A device that cannot time continuous SCL-low periods MUST advertise 0.
* These bounds govern only the stretch limit. The
  [abort cutoff](#deadlines) always applies and can end a shorter stretch
  with BUS_TIMEOUT.

**`line_state`** reports the bus lines as the device sampled them for
this snapshot:

| Bit | Meaning |
| ---: | --- |
| 0 | SDA high |
| 1 | SCL high |
| 2..6 | Reserved, zero |
| 7 | Levels sampled; if 0, bits 0 and 1 are zero |

Sample the levels at the pins whenever the device can read them, so `83`
shows both lines high and `82` shows SDA held low. During a transfer the
levels include the adapter's own drive. `line_state` explains a
BUS_BUSY result and the outcome of a [bus clear](#bus-clearing); it is
never evidence that the bus is idle and never replaces
[acquisition](#acquiring-the-bus).

**Host validation.** Use a finite deadline. Before any channel command,
validate the descriptor, the length, all fields and the reserved bytes,
including reserved bits of `features`, `std_clocks` and `line_state`
and reserved values of `controller_state` and `topology`. Fail discovery on any mismatch or
failed read.

### I²C channel configuration

The host writes two fields: `clock_khz`, described here, and `reset`,
described in [Channel reset](#channel-reset). A write sets one of
them; every other field is maintained by the adapter. Never build a
write from a report read earlier: its read-only fields are nonzero and
the write would be rejected. To change the
clock, write Feature report
`0x20 + 2i` with HID `SET_REPORT` (`bmRequestType=0x21`, `bRequest=0x09`,
`wValue=0x0320 + 2i`, `wIndex` equal to the OHBP interface number,
`wLength=64`). In the 63 data bytes, offset 8 holds the requested
`clock_khz`; every other byte MUST be zero. The write configures this
channel only.

Example: to select 400 kHz on I²C 0, write Feature `20` with data
`00 00 00 00 00 00 00 00 90 01` + 53 zeros, then read Feature `20` and
confirm `clock_khz` is `90 01`.

**Accepting or rejecting a clock write.** The device MUST either commit exactly
the requested nominal clock or reject the write by stalling the control
request, leaving the previous clock unchanged. It MUST NOT round. A
[reset](#channel-reset) is accepted in every state. Reject a clock
write for:

* a wrong length or a nonzero byte other than `clock_khz`;
* zero, or a clock the channel cannot produce;
* a clock that breaks the [execution budget](#execution-budget);
* an inhibited or resetting channel;
* a channel that is not Idle in the
  [state machine](#per-channel-state-machine): a request executing or a
  response not yet delivered.

**Supported rates.**

* General-purpose channels SHOULD accept 100 and 400 kHz; 1000 kHz is
  optional. Every rate in `std_clocks` MUST be accepted.
* Accept only rates the board and controller support within the
  applicable Standard-mode, Fast-mode or Fast-mode Plus electrical and
  timing limits. High-speed and Ultra Fast-mode are outside this profile.
* The clock is a nominal selection, not a measured frequency. Accepted
  rates describe the controller and adapter, not the attached bus. The
  system integrator and host are responsible for choosing a rate
  compatible with the complete active electrical bus, including
  unaddressed targets, pull-ups, capacitance and intervening multiplexers.

**Initial rate.** Firmware MUST select a supported rate on initialization
and after USB reset or reconnect. There is **no protocol default**. A
local controller reset MUST restore the last committed rate before the
channel becomes operational.

**Commit.** An accepted write commits atomically before the control
request completes. It generates no bus traffic or flash writes. Each
transfer uses the committed clock through STOP or abort.
[INFO reads](#i²c-info-capabilities) started after the write completes
MUST reflect the committed clock until another change or reset.

**Host rules.**

* Write only as the exclusive owner, after a completed
  [channel reset](#channel-reset) and with no command outstanding on
  the channel.
* Hold the channel lock from checking the shared clock through validation
  of the dependent transfer result.
* All target handles on one channel MUST share one verified clock cache;
  skip the write when it already matches.
* A stall does not say why the write was rejected, and a timed-out write
  may or may not have committed. After every write, read the Feature
  report back and treat its `clock_khz` and `controller_state` as
  authoritative.

### I²C data report

Requests are Output report `0x21 + 2i` and responses are Input report
`0x21 + 2i`. One report carries one complete request or response; I²C
data reports are never fragmented. Both directions use the same layout.
Offsets exclude the report ID. The `id` and `cmd` bytes, padding and
report length follow the [shared data-report rules](#data-reports).

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | Transaction ID chosen by the host; echoed in the response |
| 2 | 1 | `cmd` | Request: `0x15` I2C_TRANSFER. Response: result status, `0x00` OK |
| 3 | 2 | `address` | [Target address](#target-address); echoed in the response |
| 5 | 2 | `write_count` | Request: payload bytes to write. Response: payload bytes written |
| 7 | 2 | `read_count` | Request: bytes to read. Response: bytes read |
| 9 | `R - 10` | `data` | Request: payload bytes to write. Response: bytes read. Then zero padding |

**`write_count`** and **`read_count`** in a request give the number of
payload bytes in `data` and the length of the read phase. Neither counts
the address. In a response they give the progress actually made: equal to
the request on OK, confirmed bytes for a bus error as defined in
[Results](#results), and zero for an error that did not execute.

**`data`** in a request holds exactly `write_count` payload bytes, written
on the bus in order after the address. In an OK response `data` holds
exactly `read_count` bytes received in bus order; in an error response it
is empty.

Every response repeats `address` exactly as received. Hosts MUST check it,
together with `id`, before accepting a result.

### I2C_TRANSFER `0x15`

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

* A seven-bit address MUST be in `0x08..0x77`. The I²C specification
  reserves `0x00..0x07` and `0x78..0x7f` for general call and START byte,
  CBUS, other bus formats, High-speed master codes, the ten-bit prefix and
  Device ID. Sending them as an ordinary transfer would broadcast, switch
  bus mode or address every target, so this profile rejects them; a later
  capability may add general call explicitly. Any other value with bit 15
  clear, including one above `0x7f`, returns INVALID: the field is well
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
* Hosts MUST request probes only by explicit caller intent, never during
  discovery or as a fallback. Even an address phase can have side
  effects. Do not substitute a dummy data byte.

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

A device processes an I²C Output report in this order and stops at the
first row that applies. This table is the I²C
[validation order](#validation-order); [Results](#results) defines each
status.

| Step | Condition | Result |
| ---: | --- | --- |
| 1 | Received length is not `R_out`, `id` is zero, or the channel is not Idle (busy or resetting) | Discard: no response, no ID record |
| 2 | `id` equals the last completed ID | DUPLICATE |
| 3 | `cmd` is `0x20` / any other value except `0x15` | UNSUPPORTED / UNKNOWN_COMMAND |
| 4 | Nonzero reserved `address` bits 10..14, `write_count` larger than `data`, or nonzero padding | MALFORMED |
| 5 | Seven-bit `address` outside `0x08..0x77`; see [target address](#target-address) | INVALID |
| 6 | Ten-bit address without feature bit 0, write-read without bit 1, or probe without bit 2 (and bit 0 for ten-bit) | UNSUPPORTED |
| 7 | `w > max_write` or `r > max_read` | LIMIT |
| 8 | Controller inhibited | CONTROLLER_INHIBITED |
| 9 | `topology` 0 without feature bit 3 | BUS_BUSY; no START |
| 10 | [Acquire the bus](#acquiring-the-bus), then execute once | BUS_BUSY without START, or the transfer result; unsafe cleanup returns INTERNAL and inhibits the channel |

A report that passes step 1 is *accepted*: it records its `id` and
produces exactly one response.

DUPLICATE detects host ID reuse; see [transaction IDs](#transaction-ids).

#### Example request

For the [register-read example](#one-transaction), using seven-bit
addressing and transaction ID `0x1234`, the request is:

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | `34 12`: transaction `0x1234` |
| 2 | 1 | `cmd` | `15`: I2C_TRANSFER |
| 3 | 2 | `address` | `50 00`: seven-bit address `0x50` |
| 5 | 2 | `write_count` | `01 00`: one register byte |
| 7 | 2 | `read_count` | `02 00`: read two bytes |
| 9 | 1 | `data` | `10`: register `0x10` |

The full reports are shown in the
[wire example](#read-register-0x10-on-i²c-0-address-0x50).

### I²C payload sizing

#### I²C transaction limits

A transaction travels in one Output report and its result in one Input
report. `data` holds `R - 10` bytes, so:

* `max_write` MUST NOT exceed `R_out - 10`;
* `max_read` MUST NOT exceed `R_in - 10`.

Channels SHOULD advertise those values unless the controller is smaller.

| Report size | Largest `max_write` | Largest `max_read` | Example |
| ---: | ---: | ---: | --- |
| 64 (baseline) | 54 | 54 | Read a 32-byte EEPROM page with a two-byte offset |
| `R_out=268`, `R_in=266` | 258 | 256 | Write a two-byte offset followed by a 256-byte page |

* Hosts MUST use the actual INFO values.
* Register or memory offsets sent in `data` count toward `max_write`; the
  `address` field and the other fixed fields do not. For example, a
  combined read using a two-byte offset needs `w=2`, `r=32`.
* Hosts MUST NOT split a larger operation into several transactions.
* These are controller capacities, not guarantees about a target chip.
  Applications must respect the target's page boundaries and write-cycle
  timing.

#### Execution budget

Devices and hosts MUST reject an impossible execution budget. At the
current `clock_khz`, every supported maximum transfer MUST satisfy:

```text
operation_ms * clock_khz >= 9 * (w + r + address_bytes)
```

* Use at least 32-bit arithmetic.
* Check the write and read maxima separately, and both together if
  write-read is advertised.
* `address_bytes` is one per phase for seven-bit addressing. For ten-bit
  addressing it is two for a write, and three for a read or write-read.
* A device MUST reject a clock write that would break this inequality.
* This nominal clocking minimum is necessary but not sufficient. Firmware
  MUST also allow for clock tolerance, bus timing, scheduling and safe
  cleanup within the [execution deadline](#deadlines).
* Hosts use the formula only as a sanity check on INFO. Conformance is
  judged by measuring that every result, including worst-case
  acquisition and cleanup, arrives within `operation_ms`.

**Timing example (non-normative):** A seven-bit write-read at 100 kHz with
258 write and 256 read bytes needs `9 * (258 + 256 + 2)` clocks, or
46.44 ms, before START/STOP timing, stretching, scheduling and cleanup.
Budget for the committed clock under concurrent load.

`operation_ms` is a channel-wide upper bound, not a per-target guarantee
that a particular amount of clock stretching will be tolerated. It bounds
the complete result, not a particular instant at which the controller must
initiate abort. This profile has no per-request device timeout. A host MAY
impose a shorter local wait, but a local timeout or cancellation after
submission does not abort the bus operation or establish its result; apply
the [unknown-completion rules](#unknown-completion-and-recovery).

### I²C bus rules

Apply the committed clock before START. Honour target clock stretching
until the [abort cutoff](#deadlines) or, if nonzero, `stretch_ms`.

#### Acquiring the bus

**Choose the acquisition path** from `topology` in INFO.

* `topology` 1 (single master): use timed acquisition below.
* `topology` 0 (shared or unknown): use
  [monitored acquisition](#monitored-multi-master-acquisition-optional),
  which requires feature bit 3. If bit 3 is absent, the host MUST refuse
  access locally and the adapter MUST reject an injected request with
  BUS_BUSY without START.
* An exclusive HID open and a clock write do not establish physical bus
  ownership.

**Timed acquisition.**

* At startup, after a channel reset or after the controller was disabled,
  require both lines continuously high for the applicable I²C bus-free
  interval and then a guard of `max(50, ceil(1000 / clock_khz))`
  microseconds, using integer ceiling and the committed `clock_khz`: at
  least 50 µs and one clock period. The guard keeps a line that was just
  released, or that rises slowly through the pull-up, from being taken as
  idle.
* After the adapter's own STOP, wait only for the remainder of the
  bus-free interval. A repeated START does not insert or restart a
  bus-free interval.

**Rules for both paths.**

* Never wait for another master to finish. If a line is low, the
  required idle evidence is missing, or qualification cannot finish
  before the abort cutoff, return BUS_BUSY without START.
* Process line events before timer expiry and recheck immediately before
  driving START.
* Include worst-case qualification, the maximum transfer and cleanup in
  the advertised `operation_ms` budget.

#### Monitored multi-master acquisition (optional)

Feature bit 3 means the adapter can reliably track third-party START,
STOP and arbitration. It describes the adapter, not the wiring. A device
advertising bit 3 MUST apply this section whenever `topology` is 0.

* Tracking can be trusted only while continuously active. At startup or
  after tracking is lost (for example during sleep or peripheral disable),
  discard cached idle.
* Do not treat high lines alone as evidence of idle. Wait for an observed
  STOP, or for a documented system reset that the adapter observes while
  tracking and that quiesces every bus master before any can restart. USB
  reconnect, local controller reset and a long high data bit are not such
  evidence. A shared bus may require coordinated initialization.
* After that evidence, qualify as for timed acquisition: bus-free
  interval plus guard. Every STOP during this initial qualification
  restarts the full interval.
* A peer START cancels the current attempt: return BUS_BUSY without
  START, keep tracking, and require a later request to qualify after the
  next STOP.
* Once qualified and while tracking remains continuous, each later STOP,
  from any master, requires only the bus-free interval.

#### Bus errors

| Condition | Result |
| --- | --- |
| Another master owns the bus, required monitoring or idle evidence is absent, or SDA or SCL is low (shown by `line_state`) | BUS_BUSY; no START |
| A target holds SCL low longer than a nonzero `stretch_ms` | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| Acquisition qualification is interrupted or cannot finish before the abort cutoff | BUS_BUSY; no START |
| Known STOP, but its bus-free interval has not elapsed | Wait for the remaining interval; if it cannot finish before the abort cutoff, return BUS_BUSY without START |
| Clock stretching stalls progress until the abort cutoff | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| Arbitration is lost after START | ARBITRATION_LOST; release lines without STOP |
| STOP stalls until the abort/cleanup cutoff | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| STOP fails for an unclassified controller reason | BUS_ERROR if cleanup establishes a safe state; otherwise INTERNAL |

Apply this table to any timeout, failure or abort.

* For a STOP failure during cleanup after an earlier bus failure, retain
  the first failure if cleanup establishes a safe state; unsafe cleanup
  takes precedence as INTERNAL. The cutoff reserves cleanup time within
  the advertised execution deadline.
* Require a target ACK after every address and written octet. On NACK,
  abort. Report ADDRESS_NACK or DATA_NACK only for a confirmed phase.
* If the controller cannot classify a failure, including a NACK of unknown
  phase, return BUS_ERROR with confirmed or unknown
  [progress](#progress-counts); never guess. Unsafe cleanup still takes
  precedence.
* Never start the second phase after a failure.
* The master ACKs all but the last received byte and NACKs the last
  normally.
* No intermediate STOP, other command or automatic retry is permitted.
* On failure, attempt STOP if still in control and possible, never after
  arbitration loss.
* Firmware owns controller cleanup. Clocking a stuck target free happens
  only through an explicitly requested [bus clear](#bus-clearing).

#### Safe resume and inhibition

At initialization and after an abort, a controller is safe to resume only
when:

* any old operation cannot generate further bus activity;
* its DMA and other hardware work have stopped;
* late completions cannot modify the channel or produce an old response;
* the controller has released its SDA and SCL drives. This does not
  require another master or a stuck target to release the physical lines.

If these conditions cannot be established, the channel is inhibited as
described in [controller state](#controller-state).

#### Bus clearing

A target left mid-byte by an abort can hold SDA low indefinitely; every
later transfer then returns BUS_BUSY. A channel reset alone does not clear
this. Clocking the target free is an electrical recovery, not command
completion, and can disturb another master or a target's state. A device
MUST NOT clear the bus automatically.

**Bus clear (optional).** A device advertising feature bit 4 accepts a
[channel reset](#channel-reset) with `reset` 2 while `topology` is 1;
otherwise it stalls the write. The reset proceeds as for `reset` 1, and
in step 6, with the controller released and before it is reinitialized:

1. If SCL is low, do not clock.
2. Otherwise, while SDA is low, drive up to nine SCL pulses at no more
   than the committed clock, leaving SDA released so that each pulse
   ends a bit with NACK. Stop pulsing once SDA is high.
3. If SDA is high, generate a STOP.

The bus clear succeeds only if `line_state` then shows both lines high;
the epoch and `controller_state` report the reset as usual. Ten clocks at
the committed rate fit within the [execution budget](#execution-budget).

**Host.** Request a bus clear only by explicit user action, never
automatically, as a retry or on a shared bus. Treat interrupted target
operations as having unknown effects. Board firmware MAY also provide
recovery outside OHBP, but an OHBP transfer, clock write or `reset` 1
MUST NOT trigger it.

### Shared I²C payload buffer (non-normative)

Each independent channel can reuse one `max(max_write, max_read)` byte
buffer for both phases (56 bytes at the baseline report size). Keep the
request fields and progress counters separate from the payload.

1. Start each transfer with zero valid receive bytes. A write-only
   transfer returns no data, not a buffer of zeros or an echo of the write
   data.
2. Before a read, clear the entire receive area (`max_read` bytes) to
   zero. For write-read, wait until the write succeeds and the controller
   and DMA have released the write data, then clear before reception
   starts, without inserting a STOP. This requires a controller and driver
   that permit the work between phases without violating bus timing or
   stretching beyond an applicable limit. Use separate storage if they
   cannot.
3. Fill the buffer from offset zero with actual bus data. Only a
   successful read of all `r` bytes makes them available as response data.
   Never use initialization zeros to complete a short read. Retain the
   result until the transport no longer needs it.

Use one write-read for a register read rather than separate transfers.
Measure buffer clearing and repeated-START timing on controllers that
share storage; these are measurement targets, not performance claims.

## SPI channels

An SPI channel represents one controller and its chip selects. SPI
channel `i` uses two report IDs:

| Report | ID | Use |
| --- | --- | --- |
| Feature | `0x40 + 2i` | [INFO](#spi-info-capabilities): capabilities, limits, clock and controller state; write the [clock setting](#spi-channel-configuration) or a [channel reset](#channel-reset) |
| Output and Input | `0x41 + 2i` | [Data report](#spi-data-report): one request (Output) and its response (Input) |

SPI follows the I²C model: a read-only INFO snapshot, a writable clock,
an asynchronous [channel reset](#channel-reset) with an epoch, and one
unfragmented report per request and per response.

### Using an SPI channel

The host serializes operations on a channel; separate channels are
independent. The ordinary flow is:

1. Read the [Device Identity report](#device-identity-report-0x01) and
   check that `i < spi_count`.
2. Read Feature `0x40 + 2i` (SPI INFO). Check modes, bit order, selects
   and their polarity, and `max_exchange`, and note `reset_epoch`.
3. [Reset the channel](#channel-reset) by writing Feature `0x40 + 2i`,
   then read INFO until `reset_epoch` changes and `controller_state` is 0.
4. If needed, [write `clock_khz`](#spi-channel-configuration) and read
   back `actual_hz`.
5. Submit one SPI_EXCHANGE and wait for its complete response before the
   next command on this channel.

If anything goes wrong (a timeout, a lost or invalid response, or
inhibition), reset the channel and continue from step 4. Some conditions
cannot be detected or fixed by the host; see
[recovery limits](#recovery-limits).

| Access | Request | Success response |
| --- | --- | --- |
| Feature `0x40 + 2i` read | None | [Capabilities, clock and controller state](#spi-info-capabilities) |
| Feature `0x40 + 2i` write | `clock_khz` at offset 8, other bytes zero | None; [read back](#spi-channel-configuration) to confirm |
| Feature `0x40 + 2i` write | `reset` 1 at offset 10, other bytes zero | None; [read INFO](#channel-reset) until `reset_epoch` changes |
| Command `0x20` [SPI_EXCHANGE](#spi_exchange-0x20) | Mode, select, `count` and transmit bytes in `data` | Received bytes in `data` |

SPI_EXCHANGE is the only SPI command. I2C_TRANSFER `0x15` returns
UNSUPPORTED on SPI. The former SPI INFO command `0x01` is unassigned and
returns UNKNOWN_COMMAND; SPI discovery uses the Feature report.

### SPI INFO capabilities

Read Feature report `0x40 + 2i` with HID `GET_REPORT` (`wValue=0x0340 +
2i`, for example `0x0342` for SPI 1), exactly as for
[I²C INFO](#i²c-info-capabilities): 63 data bytes, offsets from the first
data byte, the report ID stripped exactly once, and no fragmentation or
transaction ID. An INFO read MUST NOT touch the bus, consume a pending
response, affect ID history, extend deadlines or wait for an exchange to
complete. It is not a recovery barrier.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `features` | Optional capability bits |
| 1 | 1 | `controller_state` | Whether the channel accepts commands; see [controller state](#controller-state) |
| 2 | 2 | `max_exchange` | Largest exchange in bytes |
| 4 | 1 | `cs_count` | Number of chip selects, 1..8 |
| 5 | 1 | `cs_high` | Active-high select bitmap |
| 6 | 2 | `operation_ms` | Exchange execution budget in milliseconds |
| 8 | 2 | `clock_khz` | Committed clock ceiling in kHz; writable |
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#channel-reset) |
| 11 | 1 | `reset_epoch` | Count of completed [channel resets](#channel-reset), modulo 256 |
| 12 | 4 | `actual_hz` | Nominal SCK rate in Hz produced for `clock_khz` |
| 16 | 47 | `reserved` | Zero |

`controller_state`, `operation_ms`, `clock_khz`, `reset` and
`reset_epoch` have the same offsets as in I²C INFO.

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | LSB first |
| 1..3 | Reserved, zero |
| 4, 5, 6, 7 | SPI modes 0, 1, 2 and 3 respectively |

At least one mode MUST be advertised. Mode 0 is not implied; MSB first is
always supported.

**`max_exchange`** is positive and fits one [data report](#spi-data-report);
see [payload sizing](#spi-payload-sizing).

**`cs_count`** is 1..8. Selects are logical indices `0..cs_count-1`; the
physical mapping is board-specific.

**`cs_high`** bit `n` is 1 when select `n` is active-high and 0 when it is
active-low. Bits at and above `cs_count` MUST be zero. Polarity is fixed
by the board; the host cannot change it.

**`operation_ms`** is nonzero: the longest the device spends executing one
exchange, including cleanup.

**`clock_khz`** is the committed clock ceiling, 1..65535 kHz. The
controller runs SCK at the highest rate it can produce that does not
exceed it. The host changes it by
[writing the Feature report](#spi-channel-configuration).

**`actual_hz`** is the nominal SCK rate that the controller produces for
the committed `clock_khz`. It is positive and at most
`1000 * clock_khz`. Clock tolerance is board-specific and documented
separately.

**Host validation.** Use a finite deadline. Before any channel command,
validate the descriptor, the length, all fields and the reserved bytes.
Reject reserved `features` bits, no advertised mode, a zero
`max_exchange` or one above the [payload limit](#spi-payload-sizing),
`cs_count` 0 or above 8, `cs_high` bits at or above `cs_count`, a zero
`operation_ms` or `clock_khz`, `actual_hz` zero or above
`1000 * clock_khz`, a nonzero `reset`, an unknown `controller_state`
and an impossible [execution budget](#spi-payload-sizing). Fail discovery
on any mismatch or failed read. Newer minors follow the
[INFO extension policy](#info-extension-policy).

### SPI channel configuration

The host writes two fields: `clock_khz`, described here, and `reset`,
described in [channel reset](#channel-reset). A write sets one of them,
with every other byte zero; never build a write from a report read
earlier. To change the clock, write Feature report `0x40 + 2i` with HID
`SET_REPORT` (`wValue=0x0340 + 2i`, `wLength=64`), with the requested
ceiling at offset 8. The write configures this channel only.

Example: to request at most 1.5 MHz on SPI 1, write Feature `42` with
data `00 00 00 00 00 00 00 00 dc 05` + 53 zeros, then read Feature `42`.
A controller that can produce 1 MHz and 2 MHz shows `clock_khz` `dc 05`
and `actual_hz` `40 42 0f 00` (1 MHz).

**Accepting or rejecting a clock write.** The device MUST either commit
the requested ceiling, together with the highest rate it can produce that
does not exceed it, or reject the write by stalling the control request,
leaving the previous clock unchanged. It MUST NOT exceed the ceiling.
Unlike I²C, where every accepted rate is exact, SPI controllers derive
SCK by division, so the device reports the resulting rate instead of
rejecting every inexact request. Reject a clock write for:

* a wrong length or a nonzero byte other than `clock_khz`;
* zero, or a ceiling below the lowest rate the channel can produce;
* a resulting rate that breaks the [execution budget](#spi-payload-sizing);
* an inhibited or resetting channel;
* a channel that is not Idle in the
  [state machine](#per-channel-state-machine).

**Commit.** An accepted write commits atomically before the control
request completes. It generates no bus traffic, select edges or flash
writes. Each exchange uses the committed clock throughout. INFO reads
started after the write completes MUST reflect the committed `clock_khz`
and `actual_hz` until another change or a USB reset.

**Initial rate.** Firmware MUST select a supported ceiling on
initialization and after USB reset or reconnect. There is **no protocol
default**. A local controller reset MUST restore the committed ceiling
and rate before the channel becomes operational.

**Host rules.** Write only as the exclusive owner, after a completed
channel reset and with no command outstanding. All target handles on one
channel share one verified clock cache; when targets need different
ceilings, write the clock before switching between them and skip the
write when it already matches. After every write, read the Feature report
back and treat `clock_khz`, `actual_hz` and `controller_state` as
authoritative: a stall does not say why, and a timed-out write may or may
not have committed.

### SPI data report

Requests are Output report `0x41 + 2i` and responses are Input report
`0x41 + 2i`. One report carries one complete request or response; SPI
data reports are never fragmented. Both directions use the same layout.
Offsets exclude the report ID. The `id` and `cmd` bytes, padding and
report length follow the [shared data-report rules](#data-reports).

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | Transaction ID chosen by the host; echoed in the response |
| 2 | 1 | `cmd` | Request: `0x20` SPI_EXCHANGE. Response: result status, `0x00` OK |
| 3 | 1 | `flags` | Mode, bit order and expected select polarity; echoed |
| 4 | 1 | `cs` | Chip-select index; echoed |
| 5 | 2 | `count` | Request: bytes to exchange. Response: bytes exchanged |
| 7 | `R - 8` | `data` | Request: bytes to transmit. Response: bytes received. Then zero padding |

**`flags`**:

| Bit | Meaning |
| ---: | --- |
| 0..1 | SPI mode, `2*CPOL + CPHA` |
| 2 | LSB first |
| 3 | Expected polarity of `cs`: 1 active-high, 0 active-low |
| 4..7 | Reserved, zero |

**`cs`** is a select index below `cs_count`.

**`count`** in a request is the number of full-duplex bytes, `n`, and
`data` holds exactly `n` bytes to transmit. In a response it is `n` on
OK, the confirmed [progress](#progress-counts) for BUS_TIMEOUT and
BUS_ERROR, and zero for every other error.

**`data`** in an OK response holds exactly `n` received bytes in bus
order, one per transmitted byte; in an error response it is empty.

Every response repeats `flags` and `cs` exactly as received. Hosts MUST
check both, together with `id`, before accepting a result.

### SPI_EXCHANGE `0x20`

One request is one complete exchange: assert select `cs`, clock `8*n`
cycles full duplex, then deassert. Received byte `k` is the byte sampled
while transmit byte `k` was shifted out. The host supplies any dummy
bytes needed to clock out a target's response, so a command, its dummy
cycles and its data belong in one exchange. See the
[SPI wire example](#exchange-two-bytes-on-spi-1-cs-1).

#### SPI request processing

A device processes an SPI Output report in this order and stops at the
first row that applies. [Results](#results) defines each status.

| Step | Condition | Result |
| ---: | --- | --- |
| 1 | Received length is not `R_out`, `id` is zero, or the channel is not Idle (busy or resetting) | Discard: no response, no ID record |
| 2 | `id` equals the last completed ID | DUPLICATE |
| 3 | `cmd` is `0x15` / any other value except `0x20` | UNSUPPORTED / UNKNOWN_COMMAND |
| 4 | `count` larger than `data`, reserved `flags` bits set, or nonzero padding | MALFORMED |
| 5 | `count` zero, or `cs` not below `cs_count` | INVALID |
| 6 | Mode not advertised, LSB first without feature bit 0, or `flags` bit 3 differs from the `cs_high` bit of `cs` | UNSUPPORTED |
| 7 | `count > max_exchange` | LIMIT |
| 8 | Controller inhibited | CONTROLLER_INHIBITED |
| 9 | Execute once | OK, or BUS_TIMEOUT or BUS_ERROR with progress; unsafe cleanup returns INTERNAL and inhibits the channel |

A report that passes step 1 is *accepted*: it records its `id` and
produces exactly one response. Steps 2 to 8 do not touch any pin.

### SPI payload sizing

An exchange travels in one Output report and its result in one Input
report, so `max_exchange` MUST NOT exceed `min(R_out, R_in) - 8`.
Channels SHOULD advertise that value unless the controller is smaller.

| Report size | Largest `max_exchange` | Example |
| ---: | ---: | --- |
| 64 (baseline) | 56 | Read 52 bytes after a four-byte flash read command and address |
| 268 | 260 | Program a 256-byte flash page after its four-byte command and address |

* Hosts MUST use the actual INFO value and MUST NOT split an exchange
  across requests: the select is deasserted between requests, which ends
  most target commands.
* These are controller capacities, not guarantees about a target chip.

**Execution budget.** Devices and hosts MUST reject an impossible budget.
At the committed rate, the largest exchange MUST satisfy:

```text
operation_ms * actual_hz >= 8000 * max_exchange
```

* Use at least 64-bit arithmetic.
* A device MUST reject a clock write whose resulting rate would break this
  inequality.
* This nominal clocking minimum is necessary but not sufficient. Firmware
  MUST also allow for select setup and hold, inter-byte gaps, scheduling
  and safe cleanup within the [execution deadline](#deadlines).

### SPI bus rules

**Mode.** Mode is `2*CPOL + CPHA` and MUST be advertised. CPOL sets the
idle clock level; CPHA 0 samples on the leading edge, 1 on the trailing
edge.

| Mode | CPOL | CPHA | Required INFO feature bit |
| ---: | ---: | ---: | ---: |
| 0 | 0 | 0 | 4 |
| 1 | 0 | 1 | 5 |
| 2 | 1 | 0 | 6 |
| 3 | 1 | 1 | 7 |

**Bit order.** `flags` bit 2 selects LSB first instead of MSB first within
each byte and requires feature bit 0.

**Chip select.** `flags` bit 3 MUST equal the advertised `cs_high` bit
for `cs`. It asserts the host's expected polarity and never changes
wiring or idle levels.

**Exchange.**

* Establish inactive select levels before enabling outputs at startup and
  after reset. Keep all selects inactive while configuring mode, order and
  clock.
* Assert only the requested select once, clock exactly `8*n` cycles full
  duplex in byte order on success, then deassert. Return one byte per
  transmitted byte.
* Gaps between bytes are allowed. There is no guaranteed cadence and no
  select hold across requests.
* On failure, stop clocking, deassert the select and return SCK to its
  idle level before replying.

**Errors.**

| Condition | Result |
| --- | --- |
| The exchange is incomplete at the [abort cutoff](#deadlines), for example a stalled controller or DMA | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| The controller reports a failure, for example an overrun or mode fault | BUS_ERROR if cleanup establishes a safe state; otherwise INTERNAL |

SPI never returns BUS_BUSY, ADDRESS_NACK, DATA_NACK or ARBITRATION_LOST:
the adapter is the only master and SPI has no acknowledgement. A target
that does not drive valid data causes no detectable error; see
[recovery limits](#recovery-limits).

**Safe resume.** At initialization and after an abort, an SPI controller
is safe to resume only when:

* any old operation cannot generate further clocks or select edges;
* its DMA and other hardware work have stopped;
* late completions cannot modify the channel or produce an old response;
* every select is inactive and SCK is at the idle level last configured.

When these conditions cannot be established the channel is
[inhibited](#controller-state).

**Timing.** Boards MUST document select setup, hold and minimum inactive
timing, clock tolerance and any inter-byte gap guarantees. The wire
profile provides no programmable delays. Hosts MUST NOT approximate a
timing-sensitive sequence by splitting it across requests.

## Rules for all channels

### Commands

Commands travel only in data reports; Feature reports carry no command.
Each command's layout is owned by its family section.

| Code | Command | Family |
| --- | --- | --- |
| `0x15` | [I2C_TRANSFER](#i2c_transfer-0x15) | I²C |
| `0x20` | [SPI_EXCHANGE](#spi_exchange-0x20) | SPI |

Every other code, including the retired `0x01`, `0x02`, `0x03` and
`0x10..0x14`, is unassigned and returns UNKNOWN_COMMAND. A known command
sent to the other family returns UNSUPPORTED. Code ranges are
allocated in [Extending OHBP](#extending-ohbp).

### Protocol versions

The current protocol design uses major/minor `(0,0)`.

* This fixed value identifies the unversioned design profile, not a
  `0.0.0` release or a revision of this document. It cannot distinguish
  incompatible design edits.
* Draft peers MUST pin the same specification source revision when
  testing interoperability; matching `(0,0)` alone is not a compatibility
  claim between draft implementations. No draft implementation may claim
  released compatibility.
* For `(0,0)`, the host MUST support exactly that profile.

**Selecting a version.** The host reads the Device Identity report first;
its `protocol_version` is the device's highest supported version.

* For released versions, a new minor adds compatible functionality.
  Devices MUST implement every earlier minor of that major, including the
  exact old layouts, limits on feature bits and error meanings.
* The host MUST select its highest supported minor no greater than the
  advertised minor of the same major, or fail before opening a channel if
  no such profile exists. Data reports carry no version: the selected
  version governs every report on the interface.
* Never negotiate on a bus operation.
* Incompatible changes require a new major. Protocol release patch numbers
  do not affect wire behaviour.

**Feature report layouts.** The Device Identity, I²C INFO and SPI INFO
layouts and their reserved-zero rules remain unchanged within a major
version, except as the [INFO extension policy](#info-extension-policy)
allows. Hosts MUST stop on a mismatched response; never guess a layout.

### Discovery rules for both families

* Capabilities MUST remain constant for a given profile until reset or
  disconnect. Hosts SHOULD cache validated capabilities for the open
  channel session. The [I²C clock](#i²c-channel-configuration),
  [SPI clock](#spi-channel-configuration), controller state, `reset_epoch`
  and `line_state` are live state, not capabilities.
* All advertised combinations MUST work within the stated limits, subject
  to runtime errors. Never substitute another setting.
* Actual clock tolerance is implementation-specific and MUST be
  documented.
* The [I²C](#i²c-info-capabilities) and [SPI](#spi-info-capabilities) sections
  define family-specific feature bits and valid limit fields.
* Limits exclude the fixed data-report fields, including the I²C `address`.
  Each maximum MUST fit one data report in the direction that carries it.
* Hosts MUST reject inconsistent discovery data and MUST NOT split an
  oversized bus operation into smaller transactions.

### INFO extension policy

I²C and SPI INFO layouts and their reserved-zero rules remain unchanged
within a major version, except as this table allows:

| Field | In `(0,0)` | A later minor MAY assign | Host seeing a newer compatible minor |
| --- | --- | --- | --- |
| I²C `features` bits 5..7; SPI `features` bits 1..3 | Zero | Optional capabilities that only permit additional requests or reset values | Ignore unknown bits; never use them |
| I²C `std_clocks` bits 4..7 | Zero | Further guaranteed rates | Ignore unknown bits |
| I²C `line_state` bits 2..6 | Zero | Further diagnostics | Ignore unknown bits |
| Reserved bytes: I²C offsets 17..62; SPI offsets 16..62 | Zero | Optional information | Ignore |
| `controller_state`, `reset`, I²C `topology`, SPI `cs_count` and unused `cs_high` bits | Defined values only | Never extended | Reject unknown values: they govern safe use |

* A device sends zero in unassigned bits and bytes. Hosts reject nonzero
  unassigned bits and bytes for a version they implement.
* Interpret assignments by the version advertised in the
  [Device Identity report](#device-identity-report-0x01).
* No extension may change the meaning, limits or safe use of the base
  fields. Clock and reset writes never assign these bytes.

### Data reports

Each channel's data report carries one complete request (Output) or
response (Input); data reports are never fragmented. Every family's
layout starts with the same two fields; the [I²C](#i²c-data-report) and
[SPI](#spi-data-report) sections define the rest. Offsets exclude the
report ID.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | Transaction ID chosen by the host; echoed in the response |
| 2 | 1 | `cmd` | Request: command code. Response: result status, `0x00` OK |

**`id`** is nonzero and follows the [ID rules](#transaction-ids). The
response carries the same `id`, so a response whose `id` equals the
outstanding request's `id` is that request's result. A device silently
discards an Output report whose `id` is zero: it sends no response, so the
host sees only a timeout.

**`cmd`** in a request is the family's command. In the response the same
byte holds the [result status](#results). Only one request is outstanding
per channel, so the host knows the command from the matching `id`. Hosts
MUST match a response to the outstanding request's command and `id`, and
to the echoed fields the family defines, before accepting its result.

**Padding.** All bytes after a report's data MUST be zero. Nonzero padding
in a request returns MALFORMED; in a response it is an invalid reply.

**Report length.** Hosts MUST write exactly `R_out` bytes including the
report ID. Some backends deliver shorter or longer writes unchanged, so a
device discards an Output report of any other received length without a
response or ID record; the host sees a timeout. A host treats an Input
report whose length is not `R_in` as an invalid reply.

There is no magic, protocol version, direction or length field. The
version comes from the [Device Identity report](#device-identity-report-0x01),
the direction from the HID report type and the lengths from the counts.

### Results

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire operation completed; exact success body required |
| `0x01 MALFORMED` | Invalid length field, reserved bits or padding |
| `0x02` | Unassigned; retired VERSION, never sent |
| `0x03 UNKNOWN_COMMAND` | Unassigned command |
| `0x04 UNSUPPORTED` | Absent bus, optional feature, mode or speed setting |
| `0x05 INVALID` | Invalid address, select or zero SPI count |
| `0x06 LIMIT` | Exceeds advertised or binding capacity |
| `0x07 BUS_BUSY` | Bus currently unavailable before START; later retry may proceed without device reset |
| `0x08 DUPLICATE` | Last completed request ID reused |
| `0x09` | Unassigned; retired FRAGMENT_TIMEOUT, never sent |
| `0x0a CONTROLLER_INHIBITED` | Valid command not started because safe controller operation has not been established |
| `0x10 ADDRESS_NACK` | I²C address phase rejected |
| `0x11 DATA_NACK` | I²C data byte rejected |
| `0x12 ARBITRATION_LOST` | Lost I²C bus ownership |
| `0x13 BUS_TIMEOUT` | Execution budget exhausted or abort cutoff reached |
| `0x14 BUS_ERROR` | Other controller failure during execution |
| `0x15 INTERNAL` | Device/controller failure encountered while processing this operation; effects unknown |

**Unassigned values.** Status values `0x02`, `0x09` and `0x0b..0x0f` are
unassigned and MUST be treated as protocol errors. They are reserved for later pre-execution
conditions, not for implementation-specific reuse. Every other unknown
status is also a protocol failure, never success.

**Family-specific statuses.**

* SPI never returns BUS_BUSY, ADDRESS_NACK, DATA_NACK or
  ARBITRATION_LOST; hosts treat them on SPI as protocol errors.
* Hosts MUST reject other impossible results, for example progress above
  the request or received bytes on an I²C write.

**What each result means for execution.**

* Errors `0x01..0x0a` have empty bodies and did not execute the submitted
  operation (an earlier duplicate may have executed).
* CONTROLLER_INHIBITED proves the submitted operation did not start, but
  says nothing about any earlier operation or the current physical bus
  state. It does not reset transaction state, clear inhibition, authorize
  a retry of an uncertain earlier request or permit a later command to
  skip normal ownership and reset rules.
* INTERNAL has an empty body. From an operation that entered execution it
  remains uncertain and can include partial cleanup.
* Even zero progress counts do not prove absence of side effects.

#### Progress counts

Errors `0x10..0x14` carry progress, and `data` is empty. On I²C progress
is the response's `write_count` and `read_count`; on SPI it is the
response's `count`, the number of complete full-duplex byte pairs. Counts
are zero for every other error.

* Counts are confirmed complete bytes: only ACKed writes on I²C, and
  complete pairs on SPI. An incomplete current octet is not counted.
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

#### Validation order

Each family's request-processing table is its validation order:
[I²C](#i²c-request-processing) and [SPI](#spi-request-processing). Both
discard first, then check DUPLICATE, command, shape and reserved bits,
values, capabilities, limits and inhibition, and execute last. Only
execution can produce bus progress.

Draft `(0,0)` peers MUST use the same source revision when relying on
CONTROLLER_INHIBITED. An implementation built before assignment of `0x0a`
is not compatible with an implementation that emits it.

### Per-channel state machine

Each channel runs this state machine independently. It applies to channel
commands; Feature reports do not change it, except a channel reset.

| State | Event | Required action and next state |
| --- | --- | --- |
| Idle | Output report of length `R_out` with nonzero `id` | Validate |
| Validate | Request | Apply the family's validation order; Respond on error; otherwise Execute |
| Validate, Execute, Respond | Output report for this channel | Discard it without a response, ID record or state change |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
| Respond | Final Input delivered to the USB host | Release response state and return to Idle |
| Any | [Channel reset](#channel-reset) accepted | Publish state 2, discard queued Output reports; enter Resetting |
| Resetting | Output report for this channel | Discard it without a response, ID record or state change |
| Resetting | Reset procedure finished | Publish the new `reset_epoch` and state 0 or 1; Idle with no response |
| Any | USB reset or disconnect | Invalidate pending work and reports; apply the [reset rules](#usb-reset-and-disconnect) |

* Discard rules leave the state unchanged unless an abort is specified.
* Because the OUT endpoint is shared, the device MUST NOT withhold or
  stall it because one channel is busy. It MUST NOT replace the current
  result, queue another command or dispatch it in parallel on that
  channel.
* Hold a pending response until delivered or reset; do not abandon it on
  an execution timeout.
* Other channels MUST remain serviceable, and Input reports of different
  channels MAY interleave.

### Controller state

`controller_state` in [I²C INFO](#i²c-info-capabilities) and
[SPI INFO](#spi-info-capabilities) is 0 operational, 1 inhibited or 2
resetting; other values are reserved. It is local to one channel and
reports neither bus idle nor target health. Inhibition and recovery on
one channel MUST NOT change a sibling's state.

**Inhibition.** Each family defines when its controller is safe to
resume: [I²C](#safe-resume-and-inhibition) and [SPI](#spi-bus-rules). If
those conditions cannot be established:

* return INTERNAL for the operation that encountered the failure and
  inhibit further transfers;
* later requests return CONTROLLER_INHIBITED after normal request
  validation, and the submitted operation does not start;
* clock writes are rejected.

Only a [channel reset](#channel-reset), successful local initialization
or cleanup that establishes the conditions clears inhibition. Recheck bus
availability separately; clearance does not undo prior effects.

**Publishing state.**

* At startup and after reset or reconnect, publish 0 only once
  initialization and the safe-resume conditions succeed.
* Publish 2 from acceptance of a [channel reset](#channel-reset) until it
  completes, then 0 or 1 together with the new `reset_epoch`.
* A channel that fails initialization MAY still enumerate with state 1 if
  it can provide valid INFO, including its committed clock, and enforce
  inhibition. Do not expose fabricated discovery data.
* A local controller reset is not a clock change. Before publishing state
  0, restore the last committed clock and verify the controller produces
  it; if restoration or verification fails, remain inhibited.
* A USB reset or reconnect starts a new device initialization and MUST
  select the firmware-initialized clock. The host discovers it from INFO.

**Consistent snapshots.**

* Each GET_REPORT MUST sample the clock fields, state, `reset_epoch` and
  any line diagnostics together at one instant during the read. A read
  overlapping a transition may reflect either side, never values that did
  not coexist.
* Publish inhibition before returning the failure that caused it. Reads
  begun afterwards MUST show 1 until safe clearance.
* Static fields do not change during these transitions.

**Host caching.**

* Hosts MUST NOT let a late read replace a newer verified clock or state.
  Discard unordered snapshots for cache updates.
* A command result takes precedence over an earlier snapshot:
  CONTROLLER_INHIBITED establishes state 1; INTERNAL invalidates cached
  readiness but does not by itself prove inhibition.
* While state is 1 or 2 or readiness is unknown, withhold normal commands
  and obtain a fresh operational snapshot before resuming.
* State 0 is not a guarantee about a later command and never ends
  recovery on its own; recovery needs a read showing that a channel reset
  completed, by a changed `reset_epoch`, with state 0.

### Channel reset

A channel reset returns one I²C or SPI channel to Idle with no work, no
pending response and no ID history. It is the single recovery tool for a
channel: reset whenever the host cannot be sure what the channel is
doing.

`reset_epoch` in INFO is 0 after device initialization, including USB
reset or reconnect, and increments by one, wrapping 255 to 0, each time a
channel reset completes. Hosts only compare it for change.

**When to reset.** The host MUST reset the channel:

* after acquiring ownership, before its first clock write or command. An
  exclusive open does not prove that a previous owner left the channel
  idle;
* after completion unknown: a timeout, or a lost or invalid response;
* to clear inhibition (`controller_state` 1).

A continuing session needs no reset between transfers.

**Request.** Write the channel's Feature report (`0x20 + 2i` for I²C,
`0x40 + 2i` for SPI) with HID `SET_REPORT`, as for the clock setting,
with `reset` (offset 10) set to 1 and every other byte zero. For example,
to reset I²C 0 or SPI 1:

```text
SET_REPORT Feature 20:
20 00 00 00 00 00 00 00 00 00 00 01 + 52 zeros
SET_REPORT Feature 42:
42 00 00 00 00 00 00 00 00 00 00 01 + 52 zeros
```

`reset` 2 requests an I²C [bus clear](#bus-clearing) and is defined only
where that section permits it. A write with any other nonzero byte, any
other `reset` value, or both a clock and a reset is rejected: the device
stalls it and changes nothing. There is no response report.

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
   SPI stop clocking and deassert the select.
4. Discard any undelivered response, and withdraw any Input report for
   this channel that is queued or armed on the IN endpoint. If one cannot
   be withdrawn, wait until it has been sent. Send no Input report for
   work accepted before the reset.
5. Clear the channel's transaction-ID history.
6. Reinitialize the controller, with every SPI select inactive, and
   restore and verify the committed clock. A reset never changes the
   clock.
7. In one atomic update, increment `reset_epoch` and publish
   `controller_state` 0 if the family's safe-resume conditions hold,
   otherwise 1. The channel is then Idle.

Finish within `operation_ms` of acceptance, not counting time in step 4
spent waiting for the host to read an Input report that could not be
withdrawn. A reset whose cleanup fails still completes, leaving the
channel inhibited. A reset written while one is in progress restarts the
procedure from step 1 or joins the current one; either way `reset_epoch`
increments once, when the last accepted reset completes, and an I²C bus
clear is performed if any joined write requested it. A reset MUST NOT
generate bus traffic other than the I²C STOP or SPI deassertion in step 3
and a requested bus clear, and MUST NOT affect another channel.

**Host.**

1. Hold exclusive ownership of the channel. Stop submitting, then cancel
   and join every Output write for the channel so that none can reach the
   device after the reset.
2. Read INFO and note `reset_epoch` as `E`.
3. Write the reset. Repeating a reset is always safe; after a stall or
   control timeout, write it again or fail locally.
4. While waiting, keep reading Input reports and discard every Input
   report for this channel.
5. Read INFO until `reset_epoch` differs from `E` and `controller_state`
   is not 2. Allow `operation_ms` plus a host margin; otherwise fail
   locally. Require `controller_state` 0. On state 1 the host MAY write
   one more reset; if the channel is still inhibited, report it as
   inhibited and stop. Never repeat resets in a loop; a further attempt,
   including a bus clear, needs explicit user action.
6. Then drain, without waiting, every Input report for this channel that
   the OS received after the last read of step 4, and discard it.
7. Send the next command with the next ID of the channel's host sequence.
   The host MUST continue its sequence across resets and MUST NOT restart
   it, for example at 1.

The device withdraws or sends every old Input report before it publishes
the new epoch, but a sent report can still wait in an OS buffer. Steps 4
and 6 remove every such report; this is the guarantee. Continuing the ID
sequence is a second safeguard: an old report could match a new request
only after the sequence had advanced through all 65535 IDs. If the host
backend cannot guarantee steps 1, 4 and 6, keep the channel out of use
rather than resuming. Each OS, backend and adapter must demonstrate these
guarantees, and that a newly opened handle receives no Input report queued
before it was opened, before claiming channel recovery.

**What a reset does not do.** It does not undo or reveal the bus effects
of an aborted or lost transfer or prove that the physical bus is idle.
Only a requested I²C [bus clear](#bus-clearing) attempts to free a stuck
bus. An aborted transfer has unknown completion; never replay it
automatically.

For example, after losing the response to ID 5 on I²C 0, read Feature
`20` (epoch 3), write the reset to Feature `20`, discard Input `0x21`
while reading Feature `20` until it shows epoch 4 and state 0, drain any
queued Input `0x21`, then send the next transfer with ID 6. I²C 1 and the
SPI channels continue without rediscovery.

### Recovery limits

OHBP does not promise that a host can recover every bus failure. It
promises that every failure is detected where the bus allows it and
reported honestly: each request ends in a definitive result or
*completion unknown*, and the channel's condition is visible in INFO.

* Recovery is bounded to a [channel reset](#channel-reset), one further
  reset after an inhibited result and, on I²C, an explicitly requested
  [bus clear](#bus-clearing).
* A host MAY retry a BUS_BUSY result, which proves that no START was
  sent, only a bounded, configurable number of times within the caller's
  deadline; then it reports the bus as held.
* A USB device reset or reconnect is never automatic. It is taken only by
  explicit user action after the host has reported the condition and
  stopped, as described in [unknown completion](#unknown-completion-and-recovery).
* Beyond that the host reports the condition and stops; the remedy is
  outside OHBP, for example power cycling the target or fixing the
  wiring.

**I²C.**

| Condition | What INFO and results show | Host action |
| --- | --- | --- |
| Effects of an aborted or lost transfer | Completion unknown; a reset never reveals them | Reset; never replay automatically; report the operation as unknown |
| Controller cleanup keeps failing | `controller_state` 1 after two resets | Report the channel inhibited and stop |
| SDA held low by a target | BUS_BUSY; `line_state` `82` | Report; a bus clear only by user action, single master only |
| SDA still low after a bus clear | `line_state` `82` after the reset | Report the bus as stuck and stop |
| SCL held low | BUS_BUSY; `line_state` `81` or `80`; a bus clear does not clock | Report the bus as stuck and stop |
| Shared bus without monitoring | `topology` 0 without feature bit 3; BUS_BUSY | Refuse access |
| Another master holds the bus | BUS_BUSY or ARBITRATION_LOST | Report; retry only BUS_BUSY, within the bound above; never retry ARBITRATION_LOST automatically |
| Line levels not readable | `line_state` bit 7 clear | Report results without line diagnosis |

**SPI.**

| Condition | What INFO and results show | Host action |
| --- | --- | --- |
| Effects of an aborted or lost exchange | Completion unknown; the reset ends the select but never reveals how far the target got | Reset; never replay automatically; report the operation as unknown. Target-specific resynchronization, such as a flash reset command, is an application decision |
| Controller cleanup keeps failing | `controller_state` 1 after two resets | Report the channel inhibited and stop |
| Target absent, not driving its output, wired for another mode, or clocked too fast for the wiring | OK with wrong or constant data; SPI has no acknowledgement | Not detectable by OHBP; the application validates data, for example by reading an identification register |
| A select or clock line driven by other hardware | Nothing; SPI INFO has no line diagnostics | Not detectable; this profile assumes the adapter is the only SPI master |

A host library MUST surface these conditions as distinct errors, not as
generic timeouts, and MUST NOT escalate to a USB reset automatically.

### Ownership, timing and recovery

#### Ownership and concurrency

**One owner per channel.** Each bus channel has one host owner and at most
one outstanding request. Hosts MUST serialize requests through the
response on that channel.

* All channels share one HID interface, so an exclusive OS open claims the
  whole adapter and cannot isolate one channel.
* Typically one process or broker owns the adapter handle, demultiplexes
  Input reports by report ID and assigns each channel to one client.
* Several handles MAY share the adapter only if the backend delivers every
  Input report to every handle and the holders coordinate channel
  ownership; this is not portable.
* Each handle that receives Input reports has its own bounded queue, and
  a backend may drop reports when it is full. Every holder MUST keep
  reading its handle while it is open and discard reports for channels it
  does not own. A response lost to overflow is
  [completion unknown](#unknown-completion-and-recovery).
* If ownership cannot be established, fail locally. Concurrent
  uncoordinated use of one channel is unsupported.

**Independent channels.**

* Channels MUST maintain separate request, response and controller state,
  transaction-ID history and deadlines.
* A device MUST permit simultaneous bus execution on independent
  controllers; it MUST NOT serialize their bus-active intervals solely
  because of OHBP. Reports of different channels may be interleaved.
* Sharing CPU, memory or DMA is permitted if scheduling meets all
  advertised deadlines under concurrent load.
* Expose one channel per independent physical bus, not aliases for the
  same wires. For mutually exclusive pin mappings, expose only the active
  configuration until re-enumeration.
* No synchronized starts, cross-channel ordering or atomicity are
  promised.
* Multiple I²C target addresses or SPI chip selects on one controller use
  that same channel and are serialized; OHBP does not promise concurrent
  transactions on one controller.

#### Transaction IDs

* At the start of each host session on a channel, for example after
  acquiring ownership, choose an unpredictable nonzero initial ID, for
  example from a random source. Then increment for each new request,
  wrapping `65535` to 1. The sequence continues across
  [channel resets](#channel-reset) for every family.
* A device retains the most recent completed request ID per channel,
  including command errors, until replaced, a channel reset or a USB
  reset. An Output report is *accepted* when it passes step 1 of its
  family's request processing ([I²C](#i²c-request-processing),
  [SPI](#spi-request-processing)); every accepted report produces exactly
  one response and records its ID.
* Reject immediate reuse with DUPLICATE regardless of payload; do not
  replay cached data. This is not general deduplication. Hosts MUST NOT
  retransmit an uncertain transfer.

**Purpose of DUPLICATE.** A channel reset clears the ID history and hosts
reset after any uncertainty, so DUPLICATE does not support retries. It
catches host ID-reuse errors, such as two clients using one channel
without coordination, before any bus effect. A DUPLICATE result is a host
error: fail explicitly rather than resubmitting.

**Handoff.** A new owner does not know the previous owner's IDs. Its
first [channel reset](#channel-reset), with the Input drain in host steps
4 and 6, is what separates it from the previous owner's reports; the
unpredictable initial ID only makes an accidental match after an
incomplete drain unlikely. Neither is a substitute for the other.

#### Deadlines

**Execution.** `operation_ms` bounds execution from request receipt to
result ready, including validation, abort and cleanup.

* The device MUST determine an abort cutoff early enough to reserve
  worst-case abort, cleanup and result preparation within that budget.
* If an executing transfer remains incomplete at the cutoff, abort it; do
  not wait until the result-ready deadline to begin cleanup. Return
  BUS_TIMEOUT if cleanup is safe, or INTERNAL if it is not.
* For I²C acquisition before START, return BUS_BUSY instead when
  qualification cannot complete before the cutoff. Preserve an earlier bus
  failure as specified by the [bus rules](#bus-errors).
* The cutoff is not a wire field. The observable contract is a definitive
  result within `operation_ms`, not disclosure of an internal timer.
  Implementations and conformance fixtures MUST exercise that boundary
  rather than assume a universal percentage or fixed reserve. The cutoff
  may depend on the operation.
* Advertised limits MUST allow nominal maximum transfers to finish before
  the cutoff at every clock the device accepts, including applicable
  timing and scheduling overhead.

**Host waits.**

* USB delivery and host scheduling are extra. Hosts SHOULD allow
  documented margin and MUST bound waits.
* Feature reads and writes use a finite implementation-specific host
  deadline, because limits are not known before INFO is validated.
* For commands, budget request delivery, `operation_ms` and response
  delivery separately.

#### Unknown completion and recovery

**Completion unknown.** Timeout, disconnect, reset or an invalid reply
after submission means **completion unknown** unless a definitive result
was received.

* USB cancellation does not undo a bus action.
* Surface completion unknown separately from a reported bus timeout.
* A valid final error completes the exchange; it does not necessarily
  establish the peripheral's state.

**Recovery.** After uncertain completion or an unclean ownership handoff,
quarantine the affected channel. Closing a handle, waiting, changing ID or
sending INFO is **not** a recovery barrier.

* Use a [channel reset](#channel-reset), within the bounds of the
  [recovery limits](#recovery-limits). When those are exhausted, report
  the condition and stop.
* A USB device reset or reconnect is never automatic and is not a
  recovery step of this protocol. A user MAY take it explicitly after the
  host has reported and stopped, for example when the control endpoint no
  longer answers. It affects **all** channels: coordinate with their
  owners first, cancel and drain old host I/O, and treat unresolved
  operations on every affected channel as unknown.

#### USB reset and disconnect

Device:

* Invalidate all pending requests, ID history, queued responses and late
  driver completions.
* Abort active work safely, release bus resources and restore inactive
  selects before accepting new transfers.
* Never resume an interrupted transfer.
* If cleanup cannot establish the family's safe-resume conditions, keep
  that channel [inhibited](#controller-state) even after reset or
  reconnect.

Host:

* Reacquire ownership, verify identity, read a fresh Device Identity
  report and channel INFO, and invalidate all old configuration before
  further transfers.
* This barrier does not undo peripheral effects or authorize replay.

## USB HID binding

### Interface and endpoints

* Every adapter MUST expose exactly one OHBP HID interface with one
  top-level Application collection, Usage Page `0xFF00`, usage `0x0001`.
* The interface has one interrupt IN and one interrupt OUT endpoint,
  shared by all channels. Feature reports use the default control
  endpoint.
* Every channel command MUST be answered on that channel's data report:
  Output `0x21 + 2i` is answered on Input `0x21 + 2i` for I²C channel
  `i`, and Output `0x41 + 2i` on Input `0x41 + 2i` for SPI channel `i`.
* No transfer body contains a channel number. USB interface numbers,
  paths, VID/PID and strings are transport metadata, not channel numbers.
* The [report ID allocation](#report-id-allocation) is required for this
  OHBP profile; it is not a globally unique USB assignment. Report IDs
  outside it are reserved for future revisions, and hosts MUST NOT infer
  functionality from them. See [Extending OHBP](#extending-ohbp).

### Report descriptor

The descriptor MUST declare Feature report `0x01` and, for each advertised
channel, exactly the reports in the allocation table: Feature `0x20 + 2i`
plus Output and Input `0x21 + 2i` for I²C, and Feature `0x40 + 2i` plus
Output and Input `0x41 + 2i` for SPI.

* Every Output report has one size `R_out` and every Input report one
  size `R_in`, each including the one-byte ID. The two sizes MAY differ,
  but all channels share them.
* Feature reports `0x01`, `0x20 + 2i` and `0x40 + 2i` each have 63 data
  bytes.
* The descriptor's Report Count counts **data bytes excluding the ID** for
  Report Size 8.
* Host APIs differ in whether they include the report ID prefix.
  Normalize it exactly once.

A report ID is a HID global item, so it applies to every following main
item until changed. This template declares an adapter with one I²C and
one SPI channel and 63 data bytes in each direction (hex):

```text
06 00 ff 09 01 a1 01        Usage Page 0xFF00, usage 0x0001, Application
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
| `0x02` | Request |
| `0x03` | Response |
| `0x04` | Device Identity |
| `0x05` | I²C INFO |
| `0x06` | SPI INFO |

The report ID, not the usage, identifies the channel.

### Report sizes

* Baseline recommendation: `R_out = R_in = 64`, one report per 64-byte
  full-speed interrupt packet with suitable endpoints. This is **not** a
  universal HID limit.
* Sizes permit `11 <= R_out <= 65535` and `11 <= R_in <= 65535`, subject
  to USB speed, stack and host limits. The minimums fit one data byte
  after the nine fixed I²C fields.
* Use the actual Report Count (a wider item if needed) and endpoint
  configuration. Larger reports may require multiple packets; verify them
  separately. Never derive report size from packet size.

### Trust and identification

* Hosts MUST verify that the descriptor, Device Identity counts and
  channel INFO agree. Descriptor values do not authenticate a device.
* Hosts SHOULD require user selection or trusted configuration before bus
  access and MUST NOT identify OHBP devices by VID/PID alone.
* Implementers must use USB identifiers they are entitled to use.
* Hosts MUST establish the usage and the Feature report size before
  reading the Device Identity report. Before channel discovery, establish
  all required report sizes and ownership. If the backend cannot do so or
  cannot deliver the required reports, fail locally rather than guessing
  sizes or silently changing transfer paths.

### Addressing a bus

The host route to a bus is **(physical adapter, report ID)**. The I²C
target address or SPI chip select then selects the peripheral on that bus.

1. Enumerate candidate HID interfaces with Usage Page `0xFF00` and usage
   `0x0001`. These values are shared with other products, including
   PicoUart, so validate the Device Identity report rather than assuming
   identity.
2. Read and validate the [Device Identity report](#device-identity-report-0x01),
   its protocol version and channel counts, and the report sizes declared
   by the [report descriptor](#report-descriptor).
3. Establish ownership of the channel and read its
   [I²C INFO](#i²c-info-capabilities) or [SPI INFO](#spi-info-capabilities)
   Feature report, then [reset the channel](#channel-reset).
4. Use the paired data report ID for the request and its reply. Verify
   the [I²C clock](#i²c-channel-configuration) or
   [SPI clock](#spi-channel-configuration). Put the I²C target address in
   `address`, or the SPI select index in `cs`. Neither is a
   channel number.

See the [wire examples](#wire-examples) for concrete bus operations.

## Wire examples

These examples use an adapter with two I²C and two SPI channels and
64-byte reports. `+ N zeros` means append exactly N zero bytes. The first
byte of every report is its report ID.

| Channel | INFO | Request | Response |
| --- | --- | --- | --- |
| I²C 0 | Feature `0x20` | Output `0x21` | Input `0x21` |
| I²C 1 | Feature `0x22` | Output `0x23` | Input `0x23` |
| SPI 0 | Feature `0x40` | Output `0x41` | Input `0x41` |
| SPI 1 | Feature `0x42` | Output `0x43` | Input `0x43` |

In data reports, vertical bars separate the report ID, the fixed fields
and `data`.

### One transaction

To read two bytes from register `0x10` of an I²C target at address `0x50`
on I²C channel 0, the host does the following:

1. Read Feature report `0x01` (Device Identity) and check `i2c_count ≥ 1`.
2. Read Feature report `0x20` (I²C 0 INFO): check write-read support,
   topology and the current clock, and note `reset_epoch`.
3. Reset the channel by writing Feature report `0x20` with `reset` 1,
   then read Feature report `0x20` until `reset_epoch` changes and state
   is 0. If needed, write a new `clock_khz` and read it back.
4. Send I2C_TRANSFER (`0x15`) as Output report `0x21`, with `address`
   `0x50`, `data` holding register byte `0x10`, and a read length of two
   bytes.
5. Receive the result as **Input report `0x21`**. On success its `cmd`
   byte is `00` and it contains exactly two bytes. On error, that byte is
   the status.

The adapter performs one complete bus transaction:

```text
START → address 0x50 + write → 0x10 → repeated START
      → address 0x50 + read  → two bytes → STOP
```

The report IDs select the channel; `0x50` selects the peripheral on that
bus. To access `0x50` on I²C 1 instead, use reports `0x22` and `0x23`;
`address` stays `0x50`. See the
[complete encoded exchange](#read-register-0x10-on-i²c-0-address-0x50).

### Discover the adapter

Read Feature report `0x01`. The report describes protocol 0.0, firmware
1.2.3, MCU `RP2040`, board `Pico`, two I²C channels, two SPI channels and
no `device_uid`:

```text
GET_REPORT Feature 01:
01 4f 48 42 50 00 00 00 00 00 00 00 00 00 00 01 02 03
52 50 32 30 34 30 00 00 00 00 00 00 00 00 00 00
50 69 63 6f 00 00 00 00 00 00 00 00 00 00 00 00
02 02 + 12 zeros
```

### Read register 0x10 on I²C 0, address 0x50

Read the INFO of I²C 0, Feature report `0x20`, reset the channel and
poll INFO until the reset completes:

```text
GET_REPORT Feature 20:
20 02 00 20 00 20 00 e8 03 64 00 00 00 02 01 00 00 83 + 46 zeros
SET_REPORT Feature 20:
20 00 00 00 00 00 00 00 00 00 00 01 + 52 zeros
GET_REPORT Feature 20:
20 02 02 20 00 20 00 e8 03 64 00 00 00 02 01 00 00 83 + 46 zeros
GET_REPORT Feature 20:
20 02 00 20 00 20 00 e8 03 64 00 00 01 02 01 00 00 83 + 46 zeros
```

After the report ID `20`, the data bytes describe a channel supporting
write-read and 32 bytes in each direction, with a one-second
`operation_ms` (`e8 03`). `clock_khz` at offsets 8–9 gives the current
100 kHz setting (`64 00`). `std_clocks` `02` guarantees 100 kHz,
`topology` `01` is a single-master configuration, `stretch_ms` is zero
and `line_state` `83` shows both lines high. The
second read shows the reset in progress (`controller_state` 2); the third
shows state 0 and `reset_epoch` changed from 0 to 1, so the reset is
complete. No clock write is needed.

After the first reset of a session, any nonzero ID may start the
sequence; later resets continue it. Transaction `0x1234` writes one register byte, issues a repeated START
and reads two bytes without releasing the bus:

```text
OUT 21 | 34 12 15 50 00 01 00 02 00 | 10 + 53 zeros
IN  21 | 34 12 00 50 00 01 00 02 00 | ab cd + 52 zeros
```

The controller sends `a0 10` on the bus (address `0x50` with R/W 0, then
the register); for the read phase it sends `a1`, the same address with
R/W 1. The response echoes the ID and address, carries status `00` in the
`cmd` byte, repeats both counts and returns the two read bytes.

### Discover SPI 1

Read Feature report `0x42` (SPI 1 INFO). No peripheral clocks are
generated.

```text
GET_REPORT Feature 42:
42 f1 00 20 00 02 02 e8 03 d0 07 00 00 80 84 1e 00 + 47 zeros
```

* `features` `f1`: LSB first is available and modes 0 to 3 are
  advertised.
* `controller_state` `00`, `max_exchange` 32 (`20 00`), two selects
  (`02`), and `cs_high` `02`: CS 0 is active-low and CS 1 active-high.
* `operation_ms` 1000 (`e8 03`), `clock_khz` 2000 (`d0 07`),
  `reset_epoch` 0, and `actual_hz` 2,000,000 (`80 84 1e 00`).

Reset the channel as for I²C, by writing Feature `42` with `reset` 1 and
reading it until `reset_epoch` changes and the state is 0.

### Selecting an SPI speed

To run SPI 1 at no more than 1.5 MHz, write the ceiling and read it back.
On a controller that can produce 1 MHz and 2 MHz the device commits
1 MHz:

```text
SET_REPORT Feature 42:
42 00 00 00 00 00 00 00 00 dc 05 + 53 zeros
GET_REPORT Feature 42:
42 f1 00 20 00 02 02 e8 03 dc 05 00 01 40 42 0f 00 + 47 zeros
```

The read-back shows `clock_khz` 1500 (`dc 05`) and `actual_hz` 1,000,000
(`40 42 0f 00`). `reset_epoch` is 1 because the channel was reset after
discovery.

### Exchange two bytes on SPI 1, CS 1

Use transaction ID 2, flags `0f` (mode 3, LSB first, active-high), CS 1
and two data bytes. The response echoes `flags` and `cs` and contains
`00 ef` in receive order.

```text
OUT 43 | 02 00 20 0f 01 02 00 | 9f 00 + 54 zeros
IN  43 | 02 00 00 0f 01 02 00 | 00 ef + 54 zeros
```

To use CS 0 instead, keep report `0x43` and change `cs` and the expected
polarity bit: CS 0 is active-low, so flags become `07`.

## Extending OHBP

**Command allocation** is global:

| Range | Use |
| --- | --- |
| `0x00` | Reserved |
| `0x01..0x0f` | Discovery and management |
| `0x10..0x1f` | I²C |
| `0x20..0x2f` | SPI |
| `0x30..0xef` | Future assignments |
| `0xf0..0xff` | Reserved |

Every unassigned command returns UNKNOWN_COMMAND; a range is not
permission for private reuse.

**Adding a bus family.** Propose a specification change before shipping a
binding:

1. Assign a bus type, a 32-ID report block aligned to `0x20` from the
   reserved `0x60..0xFF`, and commands. The first 16 IDs of a block hold
   8 channels as Feature/data pairs; more channels require an explicit
   future revision, not overflow into another block. Assign a count in the Device Identity report's reserved
   bytes, and its version rules, before declaring any new report ID.
   Retain the shared interface, the Feature INFO report with controller
   state and [channel reset](#channel-reset), the flat
   [data report](#data-reports) with `id` and `cmd`, channel ownership and
   correlation. Do not repurpose existing report IDs or feature bits.
2. Define the smallest complete operation with observable start and end
   conditions. For example, a proposed 1-Wire operation could encompass
   reset, presence detection and data slots, not one USB request per edge.
   Keep timing-critical work on the controller.
3. Specify a bounded INFO layout, mandatory baseline, optional features,
   units, limits and invalid combinations. Do not invent chip selects or
   clocks for a family that has neither. Define how older profiles
   see the channel; unknown report IDs MUST NOT be used as I²C or SPI.
4. Specify electrical idle levels, ownership, timeouts, abort, partial
   effects, reset and any explicit user authorization. If a family
   requires persistent state, unsolicited events or streaming, define that
   lifecycle in a separate reviewed profile rather than weakening
   single-request rules.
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
* Which host backends other than Linux hidraw deliver every Input report
  to multiple handles, and should a portable broker protocol share one
  adapter between processes?
* Which report sizes and interrupt OUT paths work across actual host
  backends? Is a SET_REPORT fallback needed?
* Which host backends can cancel and join Output writes and keep reading
  Input reports for one channel around a channel reset, and guarantee that
  a newly opened handle receives no older Input reports? Linux hidraw
  meets the Input guarantees through a virtual device; other backends and
  real USB devices are unverified.
* Which additional timing guarantees merit portable discovery fields?
* An I²C transaction must fit one report (54 write and 54 read bytes at
  the 64-byte baseline). Do adapters that cannot use larger reports need a
  multi-report I²C mode?
* `std_clocks` guarantees only standard rates; other rates are learned by
  writing them. Is a maximum clock field needed for user interfaces?
* Should a future, separately advertised `I2C_SEQUENCE` command carry
  more than two segments, SMBus block reads or PEC? No command code is
  assigned.
* Which host backends other than Linux hidraw pass short or long Output
  writes to the device unchanged, and which pad or reject them?
* Should general call (address `0x00`) be a separately advertised I²C
  capability?
* Should SPI support holding the select across requests, for example
  through a separately advertised flag, so that a target transaction can
  exceed one report? This profile always deasserts between requests.
* SPI `clock_khz` is a u16 and caps the ceiling at 65.535 MHz. Should SPI
  INFO also report the lowest and highest producible rates instead of
  leaving the host to discover them by writing?
* Which controllers can implement the optional monitored multi-master
  acquisition and the shared-buffer approach without disrupting timing?

The bus-state, deadline and safe-resume clarifications retain the existing
wire layout and status assignments, but impose behaviour that some earlier
draft implementations or multi-master deployments may not satisfy. They
require conformance and platform validation before compatibility is
claimed.

## Specification and ownership

This document is the normative OHBP specification. Keep each rule in its
owning section; the overview, summaries and examples do not override
normative text.

| Section | Owns |
| --- | --- |
| [Reading the contract](#reading-the-contract) | Normative terminology and encoding conventions |
| [Report ID allocation](#report-id-allocation) | Report IDs, report types and channel numbering |
| [Device Identity report](#device-identity-report-0x01) | Identity, versions and channel counts |
| [I²C channels](#i²c-channels) | I²C INFO, clock setting and channel reset, data report, command layouts, capabilities and bus semantics |
| [SPI channels](#spi-channels) | SPI INFO, clock ceiling, data report, command layout, capabilities and bus semantics |
| [Rules for all channels](#rules-for-all-channels) | Command list, protocol versions, common discovery rules, INFO extension policy, shared data-report fields, results, state machine, controller state, channel reset, recovery limits, ownership, timing and recovery |
| [USB HID binding](#usb-hid-binding) | Interface, endpoints, report descriptor, report sizes and host addressing |
| [Extending OHBP](#extending-ohbp) | Command allocation and extension principles |

The [additional examples](../examples/README.md) are non-normative.
[Conformance fixtures](../tests/conformance/README.md) capture golden cases
and expected outcomes; the [host API profile](host-api.md) describes
planned language API mappings. None defines the wire.

When a rule changes, edit its owning section first. Update another section
or document only when its own contract, link, example, fixture or test is
affected. Do not copy field layouts or normative rules into summaries.
Wire changes still require matching peers and independently reviewed
conformance vectors; see [Project status](../docs/status.md).
