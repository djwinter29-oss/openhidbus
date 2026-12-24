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
* Each channel handles one request at a time. Independent channels run
  concurrently.

| Family | Feature report | Data report | Request format |
| --- | --- | --- | --- |
| I²C | INFO, clock setting and channel reset | One report per request or response | [I²C data report](#i²c-data-report) |
| SPI | None (ID reserved) | Fragmented core messages | [Core messages](#core-messages) |

For example, to use I²C channel 1 the host reads its INFO as Feature
`0x12`, writes requests as Output `0x13` and reads responses as Input
`0x13`:

```text
Host                                   Device
 |-- GET_REPORT Feature 0x12 ---------->|   INFO (control endpoint)
 |<------------------ INFO 0x12 --------|
 |-- Output 0x13: I2C_TRANSFER -------->|   request (interrupt OUT)
 |<------------ Input 0x13: response ---|   response (interrupt IN)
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
| `0x02..0x0F` | Reserved | None | None | None | Future adapter-wide reports |
| `0x10 + 2i` | [I²C INFO](#i²c-info-capabilities) | Feature | Control endpoint; read, and write for the [clock setting](#i²c-channel-configuration) | 64 bytes | Capabilities, limits, clock and controller state of I²C channel `i` |
| `0x11 + 2i` | [I²C data](#i²c-data-report) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R_out`, `R_in` | One complete request (Output) or response (Input) for I²C channel `i`; never fragmented |
| `0x20 + 2i` | Reserved | None | None | None | Kept for a future SPI Feature report; SPI INFO is currently a [command](#spi-info-0x01) |
| `0x21 + 2i` | [SPI data](#spi-framing) | Output and Input | Output host to device, interrupt OUT; Input device to host, interrupt IN | `R_out`, `R_in` | Request fragments (Output) and response fragments (Input) for SPI channel `i`, including [SPI INFO](#spi-info-0x01) |
| `0x30..0xFF` | Reserved | None | None | None | Future channel families and revisions |

* `i` is the zero-based channel number within its family, `0..7`.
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
| I²C 0 | `0x10` | `0x11` |
| I²C 1 | `0x12` | `0x13` |
| SPI 0 | None | `0x21` |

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

* I²C channel `i` uses Feature `0x10 + 2i` and data report `0x11 + 2i`;
  SPI channel `i` uses data report `0x21 + 2i`.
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
| Feature | `0x10 + 2i` | [INFO](#i²c-info-capabilities): capabilities, limits, clock and controller state; write the [clock setting](#i²c-channel-configuration) or a [channel reset](#i²c-channel-reset) |
| Output and Input | `0x11 + 2i` | [Data report](#i²c-data-report): one request (Output) and its response (Input) |

### Using an I²C channel

The host serializes operations on a channel; separate channels are
independent. The ordinary flow is:

1. Read the [Device Identity report](#device-identity-report-0x01) and
   check that `i < i2c_count`.
2. [Reset the channel](#i²c-channel-reset) by writing Feature
   `0x10 + 2i`.
3. Read Feature `0x10 + 2i` (I²C INFO). Check capabilities, limits and
   clock, and require `controller_state` 0.
4. If needed, [write `clock_khz`](#i²c-channel-configuration) and read it
   back.
5. Submit one I2C_TRANSFER and wait for its complete response before the
   next command on this channel.

If anything goes wrong (a timeout, a lost or invalid response, or
inhibition), reset the channel and continue from step 3.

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
| Feature `0x10 + 2i` read | None | [Capabilities, clock and controller state](#i²c-info-capabilities) |
| Feature `0x10 + 2i` write | `clock_khz` at offset 8, other bytes zero | None; [read back](#i²c-channel-configuration) to confirm |
| Feature `0x10 + 2i` write | `reset` 1 at offset 10, other bytes zero | None; [read INFO](#i²c-channel-reset) to confirm state |
| Command `0x15` [I2C_TRANSFER](#i2c_transfer-0x15) | Address and write bytes in `data`, `write_count`, `read_count` | Read bytes in `data` |

I2C_TRANSFER is the only I²C command. SPI commands `0x01` and `0x20`
return UNSUPPORTED on I²C. Former commands `0x02`, `0x03` (SET_CONFIG)
and `0x10..0x14` (including I2C_SYNC) are unassigned and return
UNKNOWN_COMMAND. Never guess an older layout.

### I²C INFO capabilities

Read Feature report `0x10 + 2i` with HID `GET_REPORT`
(`bmRequestType=0xA1`, `bRequest=0x01`, `wValue=0x0310 + 2i`, for example
`0x0310` for I²C 0, `wIndex` equal to the OHBP interface number,
`wLength=64`). As for the Device Identity report, offsets count from the
first of the 63 data bytes and the host strips the report ID exactly once.
There is no core header, fragmentation or transaction ID. `SET_REPORT` is
defined only for the [clock setting](#i²c-channel-configuration) and the
[channel reset](#i²c-channel-reset).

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
| 10 | 1 | `reset` | Reads zero; write 1 to [reset the channel](#i²c-channel-reset) |
| 11 | 52 | `reserved` | Zero |

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | Ten-bit addressing |
| 1 | Write-read with repeated START |
| 2 | Address probe |
| 3 | Monitored multi-master [acquisition](#acquiring-the-bus) |
| 4..7 | Reserved, zero |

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

**`controller_state`** is 0 operational or 1 inhibited; other values are
reserved. See [controller state](#controller-state).

**Host validation.** Use a finite deadline. Before any channel command,
validate the descriptor, the length, all fields and the reserved bytes.
Fail discovery on any mismatch or failed read.

#### Controller state

`controller_state` is local to this channel. It reports neither bus idle
nor target health. Inhibition and recovery on one channel MUST NOT change
a sibling's state.

**Publishing state.**

* At startup and after reset or reconnect, publish 0 only once
  initialization and the [safe-resume conditions](#safe-resume-and-inhibition)
  succeed.
* A channel that fails initialization MAY still enumerate with state 1 if
  it can provide valid INFO, including its committed nominal clock, and
  enforce inhibition. Do not expose fabricated discovery data.
* A local controller reset is not a clock change. Before publishing state
  0, restore the last committed clock and verify the controller produces
  it; if restoration or verification fails, remain inhibited.
* A USB reset or reconnect starts a new device initialization and MUST
  select the firmware-initialized rate. The host discovers that rate from
  INFO.

**Consistent snapshots.**

* Each GET_REPORT MUST sample the clock and state together at one instant
  during the read. A read overlapping a transition may reflect either
  side, never a pair that did not coexist.
* Publish inhibition before returning the failure that caused it. Reads
  begun afterwards MUST show 1 until safe clearance.
* Static fields do not change during these transitions.

**Host caching.**

* Hosts MUST NOT let a late read replace a newer verified clock or state.
  Discard unordered snapshots for cache updates.
* A command result takes precedence over an earlier snapshot:
  CONTROLLER_INHIBITED establishes state 1; INTERNAL invalidates cached
  readiness but does not by itself prove inhibition.
* While state is 1 or readiness is unknown, withhold normal commands and
  obtain a fresh operational snapshot before resuming.
* State 0 is not a guarantee about a later command and never ends
  recovery on its own; recovery needs a completed
  [channel reset](#i²c-channel-reset) followed by a fresh read.

#### INFO extension policy

* In `(0,0)`, accept only the defined values zero and one at offset 1 and
  reject nonzero offsets 10..62.
* In a released major version, a later minor MAY assign offsets 11..62 to
  optional information only. Interpret assignments by the version
  advertised in the Device Identity report.
* A device sends zero in unassigned bytes. Hosts reject nonzero unassigned
  bytes for known versions and ignore the entire area for a newer
  compatible minor.
* No extension may change the meaning, limits or safe use of the base
  fields. Clock and reset writes never assign these bytes.

### I²C channel configuration

The host writes two fields: `clock_khz`, described here, and `reset`,
described in [I²C channel reset](#i²c-channel-reset). A write sets one of
them; `controller_state` is maintained by the adapter. To change the
clock, write Feature report
`0x10 + 2i` with HID `SET_REPORT` (`bmRequestType=0x21`, `bRequest=0x09`,
`wValue=0x0310 + 2i`, `wIndex` equal to the OHBP interface number,
`wLength=64`). In the 63 data bytes, offset 8 holds the requested
`clock_khz`; every other byte MUST be zero. The write configures this
channel only.

Example: to select 400 kHz on I²C 0, write Feature `10` with data
`00 00 00 00 00 00 00 00 90 01` + 53 zeros, then read Feature `10` and
confirm `clock_khz` is `90 01`.

**Accepting or rejecting a clock write.** The device MUST either commit exactly
the requested nominal clock or reject the write by stalling the control
request, leaving the previous clock unchanged. It MUST NOT round. A
[reset](#i²c-channel-reset) is accepted in every state. Reject a clock
write for:

* a wrong length or a nonzero byte other than `clock_khz`;
* zero, or a clock the channel cannot produce;
* a clock that breaks the [execution budget](#execution-budget);
* an inhibited channel;
* a channel that is not Idle in the
  [state machine](#per-channel-state-machine): a request being assembled
  or executed, or a response not yet delivered.

**Supported rates.**

* General-purpose channels SHOULD accept 100 and 400 kHz; 1000 kHz is
  optional.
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
  [channel reset](#i²c-channel-reset) and with no command outstanding on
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

Requests are Output report `0x11 + 2i` and responses are Input report
`0x11 + 2i`. One report carries one complete request or response; I²C
data reports are never fragmented. Both directions use the same layout.
Offsets exclude the report ID.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | Transaction ID chosen by the host; echoed in the response |
| 2 | 1 | `cmd` | Request: command code. Response: result status, `0x00` OK |
| 3 | 2 | `write_count` | Request: bytes in `data`. Response: bytes written |
| 5 | 2 | `read_count` | Request: bytes to read. Response: bytes read |
| 7 | `R - 8` | `data` | Request: bytes to write. Response: bytes read. Then zero padding |

**`id`** is nonzero and follows the [ID rules](#transaction-ids). The
response carries the same `id`, so a response whose `id` equals the
outstanding request's `id` is that request's result. A device discards an
Output report whose `id` is zero.

**`cmd`** in a request is `0x15` I2C_TRANSFER; other values return
UNKNOWN_COMMAND, or UNSUPPORTED for the SPI commands `0x01` and `0x20`. In
the response the same byte holds the [result status](#results). Only one
request is outstanding per channel, so the host knows the command from
the matching `id`. Hosts MUST match a response to the outstanding
request's command and `id` before accepting its result.

**`write_count`** and **`read_count`** in a request give the number of
`data` bytes and the length of the read phase. In a response they give
the progress actually made: equal to the request on OK, confirmed bytes
for a bus error as defined in [Results](#results), and zero for an error
that did not execute.

**`data`** in a request holds exactly `write_count` bytes: the bytes
written on the bus in order, starting with the
[target address](#target-address). In an OK
response `data` holds exactly `read_count` bytes received in bus order;
in an error response it is empty. All bytes after them MUST be zero;
nonzero padding returns MALFORMED.

There is no magic, protocol version, direction or length field. The
version comes from the [Device Identity report](#device-identity-report-0x01),
the direction from the HID report type and the lengths from the counts.

### I2C_TRANSFER `0x15`

One request describes one complete transaction to a single target.
`data` starts with the one- or two-byte target address, `a` bytes long,
followed by the payload bytes. Below, `w = write_count - a` is the number
of payload bytes to write and `r = read_count`.

#### Target address

The address is encoded as it appears on the bus, with the R/W bit (bit 0
of the first byte) zero:

| First byte | `a` | Address |
| --- | ---: | --- |
| `0x10..0xee`, even | 1 | Seven-bit address `byte >> 1`, `0x08..0x77` |
| `0xf0..0xf6`, even | 2 | Ten-bit address: bits 9..8 from bits 2..1 of the first byte, bits 7..0 in the second byte; requires feature bit 0 |

For example, seven-bit `0x50` is `a0`, and ten-bit `0x2ab` is `f4 ab`.

* A first byte with R/W 1 returns MALFORMED; any other first byte returns
  INVALID.
* A `write_count` smaller than `a` returns MALFORMED.
* The address bytes do not count toward `max_write`. Require
  `w <= max_write` and `r <= max_read`.

The device sets R/W itself:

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

#### Example request

For the [register-read example](#one-transaction), using seven-bit
addressing and transaction ID `0x1234`, the request is:

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `id` | `34 12`: transaction `0x1234` |
| 2 | 1 | `cmd` | `15`: I2C_TRANSFER |
| 3 | 2 | `write_count` | `02 00`: address byte plus one register byte |
| 5 | 2 | `read_count` | `02 00`: read two bytes |
| 7 | 2 | `data` | `a0 10`: address `0x50` with R/W 0, then register `0x10` |

The full reports are shown in the
[wire example](#read-register-0x10-on-i²c-0-address-0x50).

### I²C payload sizing

#### I²C transaction limits

A transaction travels in one Output report and its result in one Input
report. `data` holds `R - 8` bytes and a request needs room for a
two-byte address, so:

* `max_write` MUST NOT exceed `R_out - 10`;
* `max_read` MUST NOT exceed `R_in - 8`.

Channels SHOULD advertise those values unless the controller is smaller.

| Report size | Largest `max_write` | Largest `max_read` | Example |
| ---: | ---: | ---: | --- |
| 64 (baseline) | 54 | 56 | Read a 32-byte EEPROM page with a two-byte offset |
| `R_out=268`, `R_in=264` | 258 | 256 | Write a two-byte offset followed by a 256-byte page |

* Hosts MUST use the actual INFO values.
* Register or memory offsets sent in `data` count toward `max_write`; the
  target address bytes and the fixed fields do not. For example, a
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
until the [abort cutoff](#deadlines).

#### Acquiring the bus

**Choose the acquisition path.**

* Feature bit 3 means the adapter can reliably track third-party
  START/STOP and arbitration; it does not describe the wiring.
* The system integrator establishes whether the physical bus is
  single-master or shared. Use timed acquisition only when the board
  configuration guarantees a single master. Otherwise, including unknown
  topology, use monitored acquisition.
* If monitoring is required but bit 3 is absent, the host MUST refuse
  access locally and the adapter MUST reject an injected request with
  BUS_BUSY.
* An exclusive HID open and a clock write do not establish physical bus
  ownership.

**Establish idle history.**

* Tracking can be trusted only while continuously active. At startup or
  after tracking is lost (for example during sleep or peripheral disable),
  discard cached idle.
* In monitored mode, do not treat high lines alone as evidence of idle.
  Wait for an observed STOP, or for a documented system reset that the
  adapter observes while tracking and that quiesces every bus master
  before any can restart. USB reconnect, local controller reset and a
  long high data bit are not such evidence.
* Until there is evidence, return BUS_BUSY without START. A shared bus
  may require coordinated initialization.
* In the single-master path, both lines high begin qualification without
  a prior STOP.

**Qualify and start.**

* After unknown history, require both lines continuously high for the
  applicable I²C bus-free interval and then a guard of
  `max(50, ceil(1000 / min_rate_khz))` microseconds, using integer ceiling
  and the committed `clock_khz` as `min_rate_khz`.
* Every STOP during this initial qualification restarts the full
  interval.
* A peer START cancels the current acquisition attempt: return BUS_BUSY
  without START, keep tracking, and require a later request to qualify
  after the next STOP.
* Once qualification completes and tracking remains continuous, each later
  ordinary STOP requires only the bus-free interval. A repeated START does
  not insert or restart a bus-free interval.
* If a known STOP's bus-free interval is still running, wait only for its
  remaining time.
* Never wait for another master to finish. If it owns the bus, the
  required monitoring or idle evidence is missing, a line is low, or
  qualification cannot finish before the abort cutoff, return BUS_BUSY
  without START.
* Process line events before timer expiry and recheck immediately before
  driving START.
* Include worst-case initial qualification, the maximum transfer and
  cleanup in the advertised `operation_ms` budget.

#### Bus errors

| Condition | Result |
| --- | --- |
| Another master owns the bus, required monitoring or idle evidence is absent, or SDA or SCL is low | BUS_BUSY; no START |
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
* Firmware owns controller cleanup; physical bus clearing is
  board-specific. Avoid unsolicited recovery clocks on shared buses.

#### Safe resume and inhibition

At initialization and after an abort, a controller is safe to resume only
when:

* any old operation cannot generate further bus activity;
* its DMA and other hardware work have stopped;
* late completions cannot modify the channel or produce an old response;
* the controller has released its SDA and SCL drives. This does not
  require another master or a stuck target to release the physical lines.

If these conditions cannot be established:

* return INTERNAL for the operation that encountered the failure and
  inhibit further transfers;
* later I2C_TRANSFER requests return CONTROLLER_INHIBITED after normal
  request validation, and the submitted operation does not start;
* clock writes are rejected.

Only a [channel reset](#i²c-channel-reset), successful local
initialization or cleanup that establishes all these conditions clears
inhibition. Publish the transition in [INFO](#controller-state). Recheck
bus availability separately; clearance does not undo prior effects.

#### Bus clearing

This profile does not define a portable bus-clear command and does not
permit an automatic bus-clear sequence. Clocking a stuck target is an
electrical recovery policy, not command completion, and may disturb
another master or a target's state.

* Board firmware MAY provide an explicit implementation-specific recovery
  path outside OHBP, but it MUST NOT be triggered by an OHBP transfer,
  clock write, channel reset or retry.
* A device must otherwise remain inhibited until independent recovery
  establishes the safe-resume conditions.
* A future profile may add a separately advertised, explicit recovery
  command only with defined electrical effects, authorization and
  target-safety requirements.

### I²C channel reset

A channel reset returns one I²C channel to Idle with no work, no pending
response and no ID history. It is the single recovery tool for I²C: reset
whenever the host cannot be sure what the channel is doing.

**When to reset.** The host MUST reset the channel:

* after acquiring ownership, before its first clock write or command. An
  exclusive open does not prove that a previous owner left the channel
  idle;
* after completion unknown: a timeout, or a lost or invalid response;
* to clear inhibition (`controller_state` 1).

A continuing session needs no reset between transfers.

**Request.** Write Feature report `0x10 + 2i` with HID `SET_REPORT`, as
for the [clock setting](#i²c-channel-configuration), with `reset`
(offset 10) set to 1 and every other byte zero. For example, to reset
I²C 0:

```text
SET_REPORT Feature 10:
10 00 00 00 00 00 00 00 00 00 00 01 + 52 zeros
```

A write with any other nonzero byte, a `reset` value other than 0 or 1,
or both a clock and a reset is malformed: the device stalls it and changes
nothing. There is no response report; the completed control request is
the acknowledgement.

**Device.** Accept a reset in every channel state, including busy and
inhibited. Before completing the control request:

1. Abort any executing transfer as at the [abort cutoff](#deadlines):
   attempt STOP if still in control, never after arbitration loss.
2. Discard any request being assembled and any undelivered response.
   Send no Input report for work accepted before the reset.
3. Clear the channel's transaction-ID history.
4. Reinitialize the controller and restore and verify the committed clock.
   A reset never changes the clock.
5. Publish `controller_state` 0 if the
   [safe-resume conditions](#safe-resume-and-inhibition) hold, otherwise 1.
6. Return to Idle.

Complete the request within `operation_ms`. A reset whose cleanup fails
still completes, leaving the channel inhibited. A reset MUST NOT generate
bus traffic other than the STOP in step 1, and MUST NOT affect another
channel.

**Host.**

1. Hold exclusive ownership of the channel. Stop submitting, then cancel
   and join every Output write for the channel so that none can reach the
   device after the reset.
2. Write the reset. Repeating a reset is always safe; after a stall or
   timeout, write it again or fail locally.
3. Discard every Input report for this channel received before the reset
   completed, including any held in host buffers or pending reads.
4. Read INFO and require `controller_state` 0 before any command. The
   snapshot also gives the current clock.
5. Send the next command with an ID different from the last ID used
   before the reset. A new owner that does not know that ID chooses its
   first ID at random.

If the host backend cannot guarantee steps 1 and 3, an old request or
response could be mistaken for a new one: keep the channel out of use
rather than resuming. Each OS, backend and adapter must demonstrate these
guarantees before claiming I²C recovery.

**What a reset does not do.** It does not undo or reveal the bus effects
of an aborted or lost transfer, prove that the physical bus is idle or
clear a stuck bus. An aborted transfer has unknown completion; never
replay it automatically.

For example, after losing the response to ID 5 on I²C 0, write the reset
to Feature `10`, discard any Input `0x11` already received, read Feature
`10` and confirm state 0, then send the next transfer with ID 6. I²C 1
and SPI continue without rediscovery.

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

SPI channel `i` sends requests as **Output `0x21 + 2i`** and receives
responses as **Input `0x21 + 2i`**. It has no Feature report;
`0x20 + 2i` stays reserved. SPI requests and responses are
[core messages](#core-messages), split into
[fragments](#spi-framing) to fit the report size.

1. Read the [Device Identity report](#device-identity-report-0x01) and
   check that `i < spi_count`.
2. Send the [INFO command](#spi-info-0x01) (`0x01`) to discover supported
   modes, bit order, speeds, transfer limit and per-select polarity.
3. Send [SPI_EXCHANGE](#spi_exchange-0x20) (`0x20`) commands, one at a
   time per channel.

### Core messages

A core message is a 14-byte header followed by exactly `length` body
octets. The [SPI framing](#spi-framing) supplies the message boundary.
Offsets are from the first header octet.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 4 | `magic` | ASCII `OHBP` (`4f 48 42 50`) |
| 4 | 1 | `major` | 0 in the current design profile; release-assigned otherwise |
| 5 | 1 | `minor` | 0 in the current design profile; release-assigned otherwise |
| 6 | 1 | `kind` | 0 request, 1 response |
| 7 | 1 | `command` | [Command](#commands); echoed even on error |
| 8 | 2 | `id` | Nonzero host [transaction ID](#transaction-ids), echoed |
| 10 | 2 | `length` | Body only; excludes header and HID padding |
| 12 | 1 | `status` | Zero in requests; [result](#results) in responses |
| 13 | 1 | `reserved` | Zero |

**Receiving a message.**

* Validate the envelope, version, command, exact body shape, values and
  capabilities before bus access, in the [validation order](#validation-order).
* Check sums and products in a wide enough type **before** allocation,
  indexing or narrowing. Reject truncation and trailing data.
* Discard messages without a complete header, matching magic, expected
  direction or usable ID. Never respond to a response.
* For a recognisable request, return the applicable error. A rejected
  request MUST NOT change bus state.
* A malformed response MUST NOT be interpreted as success.

**Response echo.** An ordinary response MUST echo the request's
major/minor version, command and transaction ID. The channel and
transaction ID together identify a transaction within the current
exchange. A VERSION response instead carries the device's supported
major/minor version while echoing the command and ID. Hosts MUST accept a
response with a different version only when its status is VERSION; they
MUST reject other mismatched responses. See
[protocol versions](#protocol-versions).

### SPI framing

Each SPI Output or Input report carries one fragment of a core message.
Let `C = R - 5` for the report direction: requests use `R_out`, responses
use `R_in`.

#### Fragment layout

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `report_id` | `0x21 + 2i`, in both directions |
| 1 | 2 | `fragment_id` | Core transaction ID |
| 3 | 2 | `fragment_offset` | Byte offset in the core message |
| 5 | `C` | `slice` | Core message slice followed by zero padding |

Offsets in SPI framing tables count the report ID as byte 0.

* Every message starts at offset zero with the entire header. Compute
  `T = 14 + length` from that header.
* The HID binding limits **T** to 65535, so an SPI exchange is at most
  65515 bytes before device limits.
* Each report takes `min(C, T - offset)` bytes; all remaining bytes in the
  report MUST be zero. The next offset is the previous offset plus the
  bytes taken.
* End exactly at T: no terminator, no packing of two messages, no empty
  final fragment. Padding is not part of the core body.
* At the 64-byte baseline, `C` is 59.

#### First report byte map

The first report of a message, in either direction, looks like this:

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `report_id` | `0x21 + 2i`, in both directions |
| 1 | 2 | `fragment_id` | Same as `id` at offset 13 |
| 3 | 2 | `fragment_offset` | `00 00` for the first report |
| 5 | 4 | `magic` | `4f 48 42 50` |
| 9 | 1 | `major` | Currently `00` |
| 10 | 1 | `minor` | Currently `00` |
| 11 | 1 | `kind` | `00` request, `01` response |
| 12 | 1 | `command` | [Command](#commands); echoed in response |
| 13 | 2 | `id` | Core transaction ID; nonzero |
| 15 | 2 | `length` | Entire body, excluding padding |
| 17 | 1 | `status` | [Status](#results); zero in requests |
| 18 | 1 | `reserved` | Zero |
| 19 | `R - 19` | `body` | Body prefix, as much as fits; zero-pad unused space |

At report size 19 the first report carries no body. In a continuation,
only bytes 0..4 repeat as framing; byte 5 resumes the core message at
`fragment_offset`, not a new header.

#### Fragment rules

**Routing and checks.**

* Route each SPI Output or Input report by its report ID to that
  channel's assembly; fragments of different channels never mix.
* Discard wrong-size reports and reports whose ID is not an advertised
  channel report before inspecting offsets.
* Require the exact report size for the direction, the core `kind`
  expected for the direction, matching nonzero outer and inner IDs,
  contiguous offsets strictly below T and an unchanged ID throughout.
* When idle, discard nonzero offsets and first reports without a valid
  magic, expected direction and matching nonzero inner and outer IDs.

**Errors during assembly.**

* A conflicting offset or ID aborts that assembly: discard the offending
  report, then return MALFORMED for the original identifiable request or
  fail the host exchange.
* For bad padding, return MALFORMED on a correlatable request or fail the
  host exchange on a response.
* Never dispatch an incomplete request.
* Hosts MUST also match the response command, version and transaction ID
  before accepting a result.

**Storage.** Devices MUST bound storage before copying a body.

* If T exceeds the binding limit, respond immediately with LIMIT for a
  request, or fail locally for a response.
* For an otherwise well-framed request too large to store, consume and
  validate the remaining slices without buffering their data, then return
  the applicable command or size error.
* No allocation proportional to an unchecked length is required.

**Fragment deadline.** SPI `fragment_ms` (from [SPI INFO](#spi-info-0x01))
bounds the gap between fragments; see [deadlines](#deadlines).

#### Efficiency guidance (non-normative)

* A body of `B` bytes takes `ceil((14 + B) / (R - 5))` reports in its
  direction. At 64 bytes, one Output holds 39 SPI exchange bytes and one
  Input holds 45 received bytes. A one-speed SPI INFO body with up to
  eight selects is 21 bytes and fits in one Input.
* Use one full-duplex exchange for command, dummy clocks and data under
  one select.
* Send successive fragments without per-fragment acknowledgements; a
  successful transfer has only one OHBP result. Queue USB I/O
  independently of controller work.
* Measure round-trip latency and sustained payload rate separately from
  the nominal peripheral clock. Compare report counts and latency at 1,
  39, 40 and 256 exchange bytes, where supported, using both the baseline
  and other descriptor sizes.

These are measurement targets, not performance claims or reasons to
change the current wire format.

### SPI INFO `0x01`

This command is mandatory on SPI channels only. Its request body is
empty. It returns the channel type, index, capabilities and all speeds in
one exchange, without peripheral access or a separate configuration
request. Offsets below are relative to the response body:

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 1 | `bus_type` | `0x02` SPI |
| 1 | 1 | `channel_id` | Stable within a bus family on this adapter |
| 2 | 2 | `fragment_ms` | Nonzero inter-fragment deadline |
| 4 | 2 | `operation_ms` | Nonzero execution budget including cleanup |
| 6 | 2 | `features` | Capability bits |
| 8 | 2 | `max_write` | Zero on SPI |
| 10 | 2 | `max_read` | Zero on SPI |
| 12 | 2 | `max_exchange` | Full-duplex exchange byte limit |
| 14 | 1 | `speed_count` | 1..255 |
| 15 | 1 | `cs_count` | Number of chip selects |
| 16 | `4 * speed_count` | `hz` | Ascending nominal clock rates in Hz, four bytes each |
| `16 + 4 * speed_count` | `ceil(cs_count / 8)` | `cs_high` | Fixed active-high select bitmap |

**Size.** Require exactly `16 + 4*speed_count + ceil(cs_count/8)` body
bytes (maximum 1068). A device MAY generate this table incrementally.

**`channel_id`** MUST equal the channel number `i` of the Output report
`0x21 + 2i` that carried the request. The adapter-wide ID and firmware
version are reported only by the
[Device Identity report](#device-identity-report-0x01).

**`features`**:

| Bit | Capability |
| ---: | --- |
| 0 | LSB first |
| 4, 5, 6, 7 | SPI modes 0, 1, 2 and 3 respectively |
| Others | Reserved, zero |

At least one mode MUST be advertised. SPI mode 0 is not implied; MSB
first is always supported. SPI exchange is mandatory.

**Limits.** `max_exchange` and `cs_count` MUST be positive; `max_write`
and `max_read` MUST be zero.

**`hz`.** Rates MUST be positive and strictly increasing. SPI transfers
select a zero-based index below `speed_count`.

**`cs_high`.** Bit `i % 8` of `cs_high[i / 8]` (integer division) is 1
for active-high select `i`, 0 for active-low. Unused high bits MUST be
zero.

### SPI_EXCHANGE `0x20`

Offsets are relative to the request body:

| Offset | Size | Field | Meaning |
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

**Bit order.** Flags bit 0 selects LSB first instead of MSB first within
each byte and requires feature bit 0.

**Chip select.**

* `cs` is a logical index below `cs_count`; the physical mapping is
  board-specific.
* Flags bit 1 MUST equal the advertised `cs_high` bit for `cs`. It asserts
  the host's expected polarity and never changes wiring or idle levels.
  Reject a mismatch with UNSUPPORTED before touching any pins.

**Exchange.**

* Require `1 <= n <= max_exchange`.
* Establish inactive select levels before enabling outputs at startup and
  after reset. Keep all selects inactive while configuring order,
  frequency and the idle clock level.
* Assert only the requested select once, clock exactly `8*n` cycles full
  duplex in byte order on success, then deassert. Return one byte per
  transmitted byte.
* Gaps between bytes are allowed. There is no guaranteed cadence and no
  select hold across commands.
* On failure, stop clocking and deassert before replying. A target that
  does not drive valid data need not cause a detectable controller error.

**Timing.** Boards MUST document select setup, hold and minimum inactive
timing, clock tolerance and any inter-byte gap guarantees. The wire
profile provides no programmable delays. Hosts MUST NOT approximate a
timing-sensitive sequence by splitting it across commands.

## Rules for all channels

### Commands

Commands travel only in data reports; Feature reports carry no command.
Each command's layout is owned by its family section.

| Code | Command | Family |
| --- | --- | --- |
| `0x01` | [INFO](#spi-info-0x01) | SPI |
| `0x15` | [I2C_TRANSFER](#i2c_transfer-0x15) | I²C |
| `0x20` | [SPI_EXCHANGE](#spi_exchange-0x20) | SPI |

Every other code is unassigned and returns UNKNOWN_COMMAND. A known
command sent to the other family returns UNSUPPORTED. Code ranges are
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
  no such profile exists. It uses that version in every core request.
* Never negotiate on a bus operation.
* Incompatible changes require a new major. Protocol release patch numbers
  do not affect wire behaviour.

**Version errors.** An SPI request with an unsupported version gets
VERSION in the device's supported envelope, echoing command and ID. Hosts
MUST stop on VERSION or a mismatched response; do not guess a layout. I²C
data reports carry no version and never return VERSION.

**Feature report layouts.** The Device Identity and I²C INFO layouts and
their reserved-zero rules remain unchanged within a major version, except
for the [I²C INFO extension area](#info-extension-policy).

### Discovery rules for both families

* Capabilities MUST remain constant for a given profile until reset or
  disconnect. Hosts SHOULD cache validated capabilities for the open
  channel session. The [I²C clock](#i²c-channel-configuration) and
  controller state are live state, not capabilities.
* All advertised combinations MUST work within the stated limits, subject
  to runtime errors. Never substitute another setting.
* Actual clock tolerance is implementation-specific and MUST be
  documented.
* The [I²C](#i²c-info-capabilities) and [SPI](#spi-info-0x01) sections
  define family-specific feature bits and valid limit fields.
* Limits exclude command fields. Each maximum MUST fit the binding in both
  directions, including the longest enabled prefix.
* Hosts MUST reject inconsistent discovery data and MUST NOT split an
  oversized bus operation into smaller transactions.

### Results

| Status | Meaning |
| --- | --- |
| `0x00 OK` | Entire operation completed; exact success body required |
| `0x01 MALFORMED` | Invalid envelope, reserved bits, length or fragment sequence |
| `0x02 VERSION` | Incompatible protocol version |
| `0x03 UNKNOWN_COMMAND` | Unassigned command |
| `0x04 UNSUPPORTED` | Absent bus, optional feature, mode or speed setting |
| `0x05 INVALID` | Invalid enum, address, select, zero clock or zero SPI count |
| `0x06 LIMIT` | Exceeds advertised or binding capacity |
| `0x07 BUS_BUSY` | Bus currently unavailable before START; later retry may proceed without device reset |
| `0x08 DUPLICATE` | Last completed request ID reused |
| `0x09 FRAGMENT_TIMEOUT` | Incomplete request expired before execution |
| `0x0a CONTROLLER_INHIBITED` | Valid I²C command not started because safe controller operation has not been established |
| `0x10 ADDRESS_NACK` | I²C address phase rejected |
| `0x11 DATA_NACK` | I²C data byte rejected |
| `0x12 ARBITRATION_LOST` | Lost I²C bus ownership |
| `0x13 BUS_TIMEOUT` | Execution budget exhausted or abort cutoff reached |
| `0x14 BUS_ERROR` | Other controller failure during execution |
| `0x15 INTERNAL` | Device/controller failure encountered while processing this operation; effects unknown |

**Unassigned values.** Status values `0x0b..0x0f` are unassigned and MUST
be treated as protocol errors. They are reserved for later pre-execution
conditions, not for implementation-specific reuse. Every other unknown
status is also a protocol failure, never success.

**Family-specific statuses.**

* I²C never returns VERSION or FRAGMENT_TIMEOUT.
* CONTROLLER_INHIBITED is an I²C result only. On any other channel it is
  an impossible response and MUST fail locally as a protocol error.
* Hosts MUST reject other impossible results, for example DATA_NACK on
  SPI, unequal SPI counts or received bytes on a write.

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

Errors `0x10..0x14` carry progress as `sent:u16, received:u16` and nothing
else. On I²C these are the response's `write_count` and `read_count`, and
`data` is empty; both counts are zero for every other I²C error.

* Counts are confirmed complete bytes: only ACKed writes on I²C, and
  complete pairs on SPI (equal counts). An incomplete current octet is
  not counted.
* The I²C write count covers `data` as sent, so it includes the address
  bytes once the whole write address phase is ACKed and is zero after an
  address NACK. The read-phase address is never counted.
* Use `0xffff` for a count that cannot be established, and only for a
  direction the operation uses. Otherwise never exceed the request.
* No partial read data is returned.
* ARBITRATION_LOST uses the same rules. Arbitration loss never generates
  STOP; releasing the controller drive is the required cleanup action.

#### Validation order

After the [framing](#spi-framing) discard and size rules, validate in this
order, stopping at the first failure:

1. Envelope (request status and reserved byte zero), then protocol
   version. I²C data reports have neither, so this step does not apply to
   them.
2. Immediate duplicate ID, then command assignment, then channel family.
   A known command for a different family returns UNSUPPORTED.
3. Exact body shape including embedded lengths, then reserved bits
   (MALFORMED). An unknown command has no assumed body layout. On I²C this
   covers zero padding after `write_count` bytes, an address R/W bit of 1
   and `write_count` smaller than the address.
4. Enum ranges, address, select and positive SPI length (INVALID), then
   advertised modes, optional features, flags, polarity and speed setting
   (UNSUPPORTED), then data maxima (LIMIT).
5. For I2C_TRANSFER, return CONTROLLER_INHIBITED when the channel remains
   inhibited.
6. For I2C_TRANSFER, check bus acquisition (BUS_BUSY), then execute once.
   Only execution can produce bus progress. Report the first bus failure;
   if cleanup cannot establish a safe controller state, return INTERNAL
   and inhibit the channel (see
   [safe resume](#safe-resume-and-inhibition)).

Draft `(0,0)` peers MUST use the same source revision when relying on
CONTROLLER_INHIBITED. An implementation built before assignment of `0x0a`
is not compatible with an implementation that emits it.

### Per-channel state machine

Each channel runs this state machine independently. It applies to channel
commands; Feature reports do not change it, except an I²C channel reset.

| State | Event | Required action and next state |
| --- | --- | --- |
| Idle | I²C Output report with nonzero `id` | Validate |
| Idle | Valid first SPI slice | Start assembly; go directly to Validate if complete, otherwise Receive |
| Receive | Next valid slice | Advance offset; remain in Receive or enter Validate at T |
| Receive | Conflict, bad padding or gap expiry | Clear assembly; Respond with the framing error for the original identifiable request, otherwise return to Idle |
| Validate | Complete message | Apply the validation order; Respond on error or SPI INFO; enter Execute for transfers |
| Validate, Execute, Respond | Output report for this channel | Discard it without a response, ID record or state change |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
| Respond | Final Input delivered to the USB host | Release response state and return to Idle |
| Any (I²C) | [Channel reset](#i²c-channel-reset) | Abort and discard all work and responses, clear ID history, reinitialize; Idle with no response |
| Any | USB reset or disconnect | Invalidate pending work and reports; apply the [reset rules](#usb-reset-and-disconnect) |

* Discard rules leave the state unchanged unless an abort is specified.
* An identifiable bad first slice requiring an error enters Respond
  directly.
* Because the OUT endpoint is shared, the device MUST NOT withhold or
  stall it because one channel is busy. It MUST NOT replace the current
  result, queue another command or dispatch it in parallel on that
  channel.
* Hold a pending response until delivered or reset; do not abandon it on
  an execution timeout.
* Other channels MUST remain serviceable, and Input reports of different
  channels MAY interleave.

### Ownership, timing and recovery

#### Ownership and concurrency

**One owner per channel.** Each bus channel has one host owner and at most
one outstanding normal request. Hosts MUST serialize requests through the
last response fragment on that channel.

* All channels share one HID interface, so an exclusive OS open claims the
  whole adapter and cannot isolate one channel.
* Typically one process or broker owns the adapter handle, demultiplexes
  Input reports by report ID and assigns each channel to one client.
* Several handles MAY share the adapter only if the backend delivers every
  Input report to every handle and the holders coordinate channel
  ownership; this is not portable.
* If ownership cannot be established, fail locally. Concurrent
  uncoordinated use of one channel is unsupported.

**Independent channels.**

* Channels MUST maintain separate request assembly, response state,
  transaction-ID history and deadlines.
* A device MUST permit simultaneous bus execution on independent
  controllers; it MUST NOT serialize their bus-active intervals solely
  because of OHBP. USB packets and response fragments may be interleaved
  across channels.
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

* Choose a nonzero initial ID per channel, then increment for each new
  request on that channel, wrapping `65535` to 1.
* A device retains the most recent completed request ID per channel,
  including command errors, until replaced, an I²C channel reset or a USB
  reset. It records the ID on entry to Respond once the envelope and
  version checks pass (on I²C, once the report is accepted), not for
  framing failures or VERSION.
* Reject immediate reuse with DUPLICATE regardless of payload; do not
  replay cached data. This is not general deduplication. Hosts MUST NOT
  retransmit an uncertain transfer.

**Collision after a handoff (SPI).** An I²C channel reset clears the ID
history, so the first I²C command after it cannot collide. On SPI, a new
owner's first command can collide with the previous owner's last ID.

* If the host receives a complete, validated DUPLICATE matching that
  first new command, it MAY submit that same new command with the next
  nonzero ID; the duplicate result confirms that submission was not
  executed.
* Permit at most one such fresh-ID submission. A second DUPLICATE is an
  unexpected protocol failure: fail explicitly and quarantine the channel
  rather than looping.
* This does not authorize replay of an earlier uncertain operation. An
  invalid, stale, missing or timed-out reply provides no such assurance:
  quarantine and use the recovery procedure instead.

#### Deadlines

**Fragment gap (SPI).** `fragment_ms` is the maximum gap between
consecutive fragments of one message, measured by the receiver from each
accepted non-final report.

* At or beyond expiry, discard partial state before processing more input.
  Unrelated traffic never extends the deadline.
* The device sends FRAGMENT_TIMEOUT for an identifiable partial request.
  Hosts fail locally on incomplete responses.

**Execution.** `operation_ms` bounds execution from complete request
receipt to result ready, including validation, abort and cleanup.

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
* Initial SPI INFO uses a finite implementation-specific host deadline
  covering the entire response, including all fragments, because the
  limits are not yet known. Apply advertised limits only after validating
  that channel's discovery response.
* For later exchanges, budget request delivery, `operation_ms` and
  response delivery separately. Never use the fragment gap as the deadline
  for the first result.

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

* For I²C, use a [channel reset](#i²c-channel-reset). A failed channel
  reset MUST NOT trigger an automatic USB reset.
* For SPI, or as a last resort for I²C: stop submissions, cancel and drain
  old host I/O, discard queued reports and require a confirmed USB device
  reset or physical disconnect and fresh enumeration before reuse.
* A reset affects **all** channels. Coordinate with their owners first;
  fail locally if a safe reset cannot be established. Treat unresolved
  operations on every affected channel as unknown.

#### USB reset and disconnect

Device:

* Invalidate all assemblies, ID history, queued responses and late driver
  completions.
* Abort active work safely, release bus resources and restore inactive
  selects before accepting new transfers.
* Start framing idle; never resume an interrupted transfer.
* If I²C cleanup cannot establish the
  [safe-resume conditions](#safe-resume-and-inhibition), keep that
  channel's transfers inhibited even after reset or reconnect.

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
  Output `0x11 + 2i` is answered on Input `0x11 + 2i` for I²C channel
  `i`, and Output `0x21 + 2i` on Input `0x21 + 2i` for SPI channel `i`.
* No transfer body contains a channel number. USB interface numbers,
  paths, VID/PID and strings are transport metadata, not channel numbers.
* The [report ID allocation](#report-id-allocation) is required for this
  OHBP profile; it is not a globally unique USB assignment. Report IDs
  outside it are reserved for future revisions, and hosts MUST NOT infer
  functionality from them. See [Extending OHBP](#extending-ohbp).

### Report descriptor

The descriptor MUST declare Feature report `0x01` and, for each advertised
channel, exactly the reports in the allocation table: Feature `0x10 + 2i`
plus Output and Input `0x11 + 2i` for I²C, and Output and Input
`0x21 + 2i` for SPI.

* Every Output report has one size `R_out` and every Input report one
  size `R_in`, each including the one-byte ID. The two sizes MAY differ,
  but all channels share them.
* Feature reports `0x01` and `0x10 + 2i` each have 63 data bytes.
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
85 10 09 05 95 3f b1 02     report 0x10: I²C 0 INFO Feature
85 11 09 02 95 3f 91 02     report 0x11: I²C 0 request Output
      09 03 95 3f 81 02     report 0x11: I²C 0 response Input
85 21 09 02 95 3f 91 02     report 0x21: SPI 0 request Output
      09 03 95 3f 81 02     report 0x21: SPI 0 response Input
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

The report ID, not the usage, identifies the channel.

### Report sizes

* Baseline recommendation: `R_out = R_in = 64`, one report per 64-byte
  full-speed interrupt packet with suitable endpoints. This is **not** a
  universal HID limit.
* Each direction permits `19 <= R <= 65535`, subject to USB speed, stack
  and host limits. 19 is the SPI first report.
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
3. Establish ownership of the channel and read
   [I²C INFO](#i²c-info-capabilities) or send the
   [SPI INFO command](#spi-info-0x01). Check the I²C INFO report ID, or
   the SPI `bus_type` and `channel_id`, against the selected report ID
   before bus access.
4. Use that report ID for the request and its reply. Verify the
   [I²C clock](#i²c-channel-configuration) or select an SPI speed index.
   Put the I²C target address at the start of `data`, or the SPI
   chip-select index at body offset 3. Neither is a channel number.

See the [wire examples](#wire-examples) for concrete bus operations.

## Wire examples

These examples use an adapter with two I²C and two SPI channels and
64-byte reports. `+ N zeros` means append exactly N zero bytes. The first
byte of every report is its report ID.

| Channel | INFO | Request | Response |
| --- | --- | --- | --- |
| I²C 0 | Feature `0x10` | Output `0x11` | Input `0x11` |
| I²C 1 | Feature `0x12` | Output `0x13` | Input `0x13` |
| SPI 0 | Command `0x01` | Output `0x21` | Input `0x21` |
| SPI 1 | Command `0x01` | Output `0x23` | Input `0x23` |

In I²C examples, vertical bars separate the report ID, the fixed fields
and `data`. In SPI examples they separate the HID framing, the core header
and the body.

### One transaction

To read two bytes from register `0x10` of an I²C target at address `0x50`
on I²C channel 0, the host does the following:

1. Read Feature report `0x01` (Device Identity) and check `i2c_count ≥ 1`.
2. Reset the channel by writing Feature report `0x10` with `reset` 1,
   then read Feature report `0x10` (I²C 0 INFO). Confirm state 0 and
   write-read support, and check the current clock. If needed, write a
   new `clock_khz` and read it back.
3. Send I2C_TRANSFER (`0x15`) as Output report `0x11`, with `data`
   holding address byte `a0` (`0x50`, R/W 0) and register byte `0x10`,
   and a read length of two bytes.
4. Receive the result as **Input report `0x11`**. On success its `cmd`
   byte is `00` and it contains exactly two bytes. On error, that byte is
   the status.

The adapter performs one complete bus transaction:

```text
START → address 0x50 + write → 0x10 → repeated START
      → address 0x50 + read  → two bytes → STOP
```

The report IDs select the channel; `0x50` selects the peripheral on that
bus. To access `0x50` on I²C 1 instead, use reports `0x12` and `0x13`;
the address byte stays `a0`. See the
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

Reset I²C 0, then read its INFO, Feature report `0x10`:

```text
SET_REPORT Feature 10:
10 00 00 00 00 00 00 00 00 00 00 01 + 52 zeros
GET_REPORT Feature 10:
10 02 00 20 00 20 00 e8 03 64 00 + 53 zeros
```

After the report ID `10`, the data bytes describe an operational channel
(`controller_state` at offset 1 is zero) supporting write-read and 32
bytes in each direction. `clock_khz` at offsets 8–9 gives the current
100 kHz setting (`64 00`). This is a single-master installation, and no
clock write is needed.

Transaction `0x1234` writes one register byte, issues a repeated START
and reads two bytes without releasing the bus:

```text
OUT 11 | 34 12 15 02 00 02 00 | a0 10 + 54 zeros
IN  11 | 34 12 00 02 00 02 00 | ab cd + 54 zeros
```

The request writes `a0 10` on the bus; for the read phase the controller
sends `a1`, the same address with R/W 1. The response echoes the ID,
carries status `00` in the `cmd` byte, repeats both counts and returns the
two read bytes.

### Discover SPI 1

Send INFO with transaction ID 1 as Output report `0x23`. The device
returns the `spi-mixed-selects-discovery` fixture as Input report `0x23`.
No peripheral clocks are generated.

```text
OUT 23 01 00 00 00 | 4f 48 42 50 00 00 00 01 01 00 00 00 00 00 | + 45 zeros
IN  23 01 00 00 00 | 4f 48 42 50 00 00 01 01 01 00 19 00 00 00 | 02 01 f4 01 e8 03 f1 00 00 00 00 00 20 00 02 02 40 42 0f 00 80 84 1e 00 02 + 20 zeros
```

* Input bytes 19 and 20 are `02 01`: SPI, channel 1, matching Output
  report `0x23`.
* Body offsets 14 and 15 advertise two speeds and two selects. Speed
  indices 0 and 1 mean 1 MHz and 2 MHz.
* The final body byte `02` means CS 0 is active-low and CS 1 is
  active-high.

Firmware is reported in the Device Identity report, not here.

### Selecting an SPI speed

SPI 1 above reports `speed_count=2` and this `hz` list:

| Index sent in a request | `hz` value from INFO | Nominal speed |
| ---: | --- | ---: |
| `0` | `40 42 0f 00` | 1,000,000 Hz |
| `1` | `80 84 1e 00` | 2,000,000 Hz |

To request 2 MHz, put `01` in the exchange's `speed` field. Do not put the
four-byte frequency there.

### Exchange two bytes on SPI 1, CS 1

Keep report `0x23`. Use transaction ID 2, speed index 1, mode 3, flags
`03` (LSB first, active-high), CS 1 and two data bytes. The response
contains `00 ef` in receive order.

```text
OUT 23 02 00 00 00 | 4f 48 42 50 00 00 00 20 02 00 08 00 00 00 | 01 03 03 01 02 00 9f 00 + 37 zeros
IN  23 02 00 00 00 | 4f 48 42 50 00 00 01 20 02 00 02 00 00 00 | 00 ef + 43 zeros
```

To use CS 0 instead, keep report `0x23` and change `cs` and, if needed,
the expected polarity flag.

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

1. Assign a bus type, report ID blocks from the reserved `0x30..0xFF` and
   commands. Each 16-ID block holds 8 channels as Feature/data pairs; more
   channels require an explicit future revision, not overflow into a
   reserved range. Assign a count in the Device Identity report's reserved
   bytes, and its version rules, before declaring any new report ID.
   Retain the shared interface, envelope, channel ownership, correlation
   and framing. Do not repurpose existing report IDs or feature bits.
2. Define the smallest complete operation with observable start and end
   conditions. For example, a proposed 1-Wire operation could encompass
   reset, presence detection and data slots, not one USB request per edge.
   Keep timing-critical work on the controller.
3. Specify a bounded INFO layout, mandatory baseline, optional features,
   units, limits and invalid combinations. Do not invent chip selects or
   clock indices for a family that has neither. Define how older profiles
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
* Which host backends deliver every Input report to multiple handles, and
  should a portable broker protocol share one adapter between processes?
* Which report sizes and interrupt OUT paths work across actual host
  backends? Is a SET_REPORT fallback needed?
* Which host backends can cancel and join Output writes and discard
  buffered Input reports for one channel around an I²C channel reset?
* Which additional timing guarantees merit portable discovery fields?
* An I²C transaction must fit one report (54 write and 56 read bytes at
  the 64-byte baseline). Do adapters that cannot use larger reports need a
  multi-report I²C mode?
* I²C INFO no longer lists selectable clocks, so hosts learn whether a
  rate is supported only by writing it. Is a maximum or a supported-rate
  bitmap needed for user interfaces?
* Which controllers can establish the specified multi-master bus state and
  implement the optional shared-buffer approach without disrupting timing?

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
| [SPI channels](#spi-channels) | Core message header, SPI framing, SPI INFO and exchange layouts, capabilities and bus semantics |
| [Rules for all channels](#rules-for-all-channels) | Command list, protocol versions, common discovery rules, results, state machine, ownership, timing and recovery |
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
