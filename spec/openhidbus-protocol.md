# OpenHIDBus Protocol (OHBP)

OpenHIDBus Protocol (OHBP) is a proposed open, vendor-neutral USB HID
protocol for I²C and SPI master operations. It is not an officially
recognised USB standard. Project maturity is tracked in [Project status](../docs/status.md).

An adapter exposes **one OHBP HID interface**. The HID report ID says
what a report addresses: report `0x01` describes the adapter, and each I²C
or SPI controller (a *channel*) owns one report ID. A channel's request,
response and, for I²C, INFO reports all use that ID; the HID report type
distinguishes them. The I²C target address or SPI chip select travels in
the command body, never in the report ID.

## Contents

[Report IDs](#report-id-allocation) ·
[Device Identity report](#device-identity-report-0x01) · [I²C channels](#i²c-channels) ·
[SPI channels](#spi-channels) · [Examples](#wire-examples) ·
[Shared transport](#hid-interface-reference)

## Report ID allocation

| Report ID | Name | Type | Direction / access | Size including ID | Purpose |
| --- | --- | --- | --- | --- | --- |
| `0x00` | None | None | None | None | Unused; every OHBP report is numbered |
| `0x01` | [Device Identity report](#device-identity-report-0x01) | Feature | Device to host, control endpoint; read-only | 64 bytes | Protocol version, adapter identity, firmware and channel counts |
| `0x02..0x0F` | Reserved | None | None | None | Future adapter-wide reports |
| `0x10 + i` | [I²C request](#fragment-layout) | Output | Host to device, interrupt OUT | `R_out` | Command request fragment for I²C channel `i` |
| | [I²C response](#fragment-layout) | Input | Device to host, interrupt IN | `R_in` | Command response fragment for I²C channel `i` |
| | [I²C INFO](#i²c-info-capabilities) | Feature | Device to host, control endpoint; read-only | 64 bytes | Capabilities, limits, clock and controller state of I²C channel `i` |
| `0x20..0x2F` | Reserved | None | None | None | Future channel family |
| `0x30 + i` | [SPI request](#fragment-layout) | Output | Host to device, interrupt OUT | `R_out` | Command request fragment for SPI channel `i`, including [SPI INFO](#command-0x01-info) |
| | [SPI response](#fragment-layout) | Input | Device to host, interrupt IN | `R_in` | Command response fragment for SPI channel `i` |
| `0x40..0xFF` | Reserved | None | None | None | Future revisions |

`i` is the zero-based channel number within its family, `0..15`. Only
channels advertised by [Device Identity report](#device-identity-report-0x01) exist:
I²C `0x10..0x10 + i2c_count - 1` and SPI `0x30..0x30 + spi_count - 1`.
A device MUST NOT declare other report IDs, and hosts MUST NOT use them.

For example, an adapter with two I²C controllers and one SPI controller
declares reports `0x01`, `0x10`, `0x11` and `0x30`. To use I²C 1, read
Feature `0x11` for its INFO, write its requests as Output `0x11` and read
its responses as Input `0x11`.

All reports share one interrupt OUT endpoint, one interrupt IN endpoint
and the control endpoint. Each channel nevertheless has its own request
state, so independent controllers can run concurrently. Every Output report
has one size `R_out` and every Input report one size `R_in`, read from the
[report descriptor](#usb-hid-binding); the recommended baseline is 64 bytes
including the ID in each direction. Both Feature reports have 63 data bytes
after the ID. All usages are on HID Usage Page `0xFF00`.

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

## Device Identity report `0x01`

Open the OHBP HID interface and read **Feature report `0x01`** using HID
`GET_REPORT`. It contains the protocol version, adapter identity, firmware
version and the number of channels of each family. There is no OHBP
command, transaction ID or fragmentation. Reading it MUST NOT access
peripheral buses.

### Device Identity layout

The report carries 63 data bytes. Offsets count from the first data byte;
the HID report ID `0x01` that precedes them on the wire is transport
framing, not a field. Multibyte numbers are little-endian. It is not a
core message.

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
identifies the device as an OpenHIDBus adapter, not a vendor product; the
vendor-defined usage `0xFF00:0x0001` is widely shared, so this fixed value
is how hosts distinguish OHBP from unrelated reports. Vendor and model
identification belongs to USB VID/PID and the manufacturer and product
strings, which require no OHBP registry.

**`device_uid`** is a stable opaque 8-byte identifier of this adapter
unit, for example a silicon unique ID; all zero means unavailable. A longer
source identifier MUST be reduced to 8 bytes by a fixed
implementation-specific method. Adapters SHOULD report the same value as
16 uppercase hexadecimal characters, in transmission order, in their USB
serial string. The value is neither authenticated nor guaranteed globally
unique, so hosts MUST NOT group or select ambiguous adapters by
`device_uid` alone.

**`protocol_version`** is the highest supported core version, as in the
[core header](#core-messages). This report's layout is fixed for a
protocol major version.

**`firmware_version`** `01 02 03` denotes 1.2.3; `00 00 00` means
unavailable. It is diagnostic only, never a compatibility or feature test.

**`mcu_name`** and **`board_name`** are free text supplied by the
firmware, for example `RP2040` and `Pico`: printable ASCII
(`0x20..0x7E`), terminated by NUL (`0x00`) and zero-padded to 16 bytes; a
16-character value has no terminator. All zero means unavailable. They are
informational only. OHBP assigns no values, and hosts MUST NOT use them to
select features, behaviour or compatibility; capabilities come only from
channel INFO.

**`i2c_count`** and **`spi_count`** are each 0..16. I²C channel `i` uses
report ID `0x10 + i` and SPI channel `i` uses `0x30 + i`. Channel numbers
are dense from zero within each family. An adapter MAY have zero channels
of either family, but MUST have at least one channel in total. Counts and
the physical bus behind each channel number MUST stay stable across
reconnects while the adapter configuration is unchanged.

Hosts always read all 63 data bytes and decode them according to
`protocol_version`. Later revisions MAY assign fields in the reserved
bytes but MUST NOT move or redefine fields of the same protocol major
version. Devices MUST send reserved bytes as zero.

Hosts MUST reject a wrong `product_id` or length, a count above
16, both counts zero, or a name byte outside `0x20..0x7E` before its first
NUL or nonzero after it. Hosts MUST reject nonzero reserved bytes when
`protocol_version` is a version they implement, and MUST ignore them when
it is a higher minor version of a major version they implement. Where the
backend exposes the report descriptor, hosts MUST verify that it declares
exactly the reports implied by the counts, with the sizes defined below.
Hosts MUST validate channel INFO before accessing its bus. After reset,
disconnect or reconfiguration, rediscover rather than using cached counts.

For USB, use class `GET_REPORT` with `bmRequestType=0xA1`, `bRequest=0x01`,
`wValue=0x0301` (Feature, report ID 1), `wIndex` equal to the OHBP
interface number and `wLength=64` (report ID plus 63 data bytes). Host
APIs differ in whether they return the report ID prefix; strip it exactly
once before decoding the data bytes. A failed, short or malformed
read MUST fail discovery, not return default information. The host MUST bound
the read with a finite implementation-specific deadline. The device MUST
reject `SET_REPORT` for this read-only report. Reads MAY occur while bus
channels are active and MUST NOT disrupt their operation.

## I²C channels

I²C channel `i` uses **report ID `0x10 + i`** for its Output requests,
Input responses and Feature INFO. This section writes that ID as `RID`.

### Using an I²C channel

An I²C channel represents one controller and one physical bus. The host
serializes operations on that channel; separate channels are independent.
The ordinary flow is:

1. Read [Device Identity report](#device-identity-report-0x01) and check that
   `i < i2c_count`.
2. Read Feature `RID` (I²C INFO). Check capabilities, limits, clock and
   `controller_state`.
3. If controller state is inhibited, do not issue commands. If ownership
   is uncertain and the controller is operational, complete
   [I2C_SYNC](#i2c_sync-0x14), then read INFO again.
4. If needed, use SET_CONFIG to select an advertised clock.
5. Submit one I2C_TRANSFER and wait for its complete response before the
   next command on this channel.

INFO is a read-only snapshot, not an ordering barrier. SYNC orders
communication but does not check whether the physical bus is idle. A
transfer that times out or loses its response may have reached the target;
never replay it automatically. These distinctions govern the detailed
rules below.

Report IDs and command codes are separate namespaces. Commands travel in
Output and Input reports `RID` and use transaction IDs; INFO is a Feature
report and uses neither.

| Access | Request body | Success data |
| --- | --- | --- |
| Feature `RID` INFO | None; host reads only | [Capabilities, clock and controller state](#i²c-info-capabilities) |
| COMMAND:0x03 SET_CONFIG | `clock_khz:u16` | Applied `clock_khz:u16` |
| COMMAND:0x15 I2C_TRANSFER | `target:u16, w:u16, r:u16, tx:bytes[w]` | `rx:bytes[r]` |
| COMMAND:0x14 I2C_SYNC | `token:bytes[8]` | Echo token; [recovery only](#i2c_sync-0x14) |

Command `0x01` is SPI-only (UNSUPPORTED on I²C). Former commands
`0x02` and `0x10..0x13` are unassigned (UNKNOWN_COMMAND). Never guess an older layout.

### I²C INFO capabilities

Read Feature report `RID` with HID `GET_REPORT` (`bmRequestType=0xA1`,
`bRequest=0x01`, `wValue=0x03RID`, for example `0x0310` for I²C 0,
`wIndex` equal to the OHBP interface number, `wLength=64`). The report
carries 63 data bytes. Offsets count from the first data byte; the report
ID that precedes them on the wire is transport framing, not a field, and is
stripped exactly once as for the
[Device Identity report](#device-identity-report-0x01). No core header,
fragmentation or transaction ID. Reject `SET_REPORT`. Reads MUST NOT touch
the bus, consume a pending response, affect ID history, extend deadlines
or wait for a transaction to complete. A read is not a recovery barrier.

| Offset | Type | Field | Meaning |
| ---: | --- | --- | --- |
| 0 | u8 | `features` | Bit 0 ten-bit addressing, 1 write-read, 2 address probe, 3 monitored multi-master acquisition; others zero |
| 1 | u8 | `speed_count` | 1..16 |
| 2 | u16 | `buffer_bytes` | Read-only payload capacity, at least `max(max_write, max_read)` |
| 4 | u16 | `max_write` | Positive write byte limit |
| 6 | u16 | `max_read` | Positive read byte limit |
| 8 | u16 | `fragment_ms` | Nonzero inter-fragment deadline |
| 10 | u16 | `operation_ms` | Nonzero execution budget including cleanup |
| 12 | u16 | `clock_khz` | Currently committed nominal clock, one of the supported rates |
| 14 | u16[speed_count] | `speeds` | Supported nominal clocks in whole kHz, strictly increasing, 1..1000 |
| 14 + 2 * speed_count | bytes[32 - 2 * speed_count] | `padding` | Zero through offset 45 |
| 46 | u8 | `controller_state` | 0 operational, 1 inhibited; other values reserved |
| 47 | bytes[16] | `reserved` | Zero |

Use a finite host deadline. Before any channel command validate the
descriptor, length, all fields and padding. Fail discovery on
any mismatch or failed read. Seven-bit addressing, write and read are
mandatory. Combined transfers use independent directional limits; neither
their sum nor the storage capacity replaces those limits. `buffer_bytes`
is informational payload capacity, not a transaction limit, allocation
size or a requirement for contiguous RAM. For separate buffers report the
largest usable single-phase capacity. Hosts validate transfers against
`max_write` and `max_read` even if `buffer_bytes` is larger.

`controller_state` is local to this channel. It reports neither bus
idle nor target health. At startup and after reset or reconnect, publish 0
only once initialization and the [safe-resume conditions](#i²c-bus-rules)
succeed. A channel that fails initialization MAY still enumerate with state
1 if it can provide valid INFO, including its committed nominal clock, and
enforce inhibition. Do not expose fabricated discovery data. Inhibition
and recovery on one channel MUST NOT change sibling state.

A local controller reset is not a clock change. Before publishing state 0,
restore the last committed clock and verify it is advertised; if restoration
or verification fails, remain inhibited. A USB reset or reconnect starts a
new device initialization and MUST select the firmware-initialized
advertised rate. The host discovers that rate from INFO.

Each GET_REPORT MUST sample the clock and state together at one instant
during the read. A read overlapping a transition may reflect either side,
never a pair that did not coexist. Publish inhibition before returning the
failure that caused it. Reads begun afterwards MUST show 1 until safe
clearance. Static fields do not change during these transitions.

Hosts MUST NOT let a late read replace a newer verified clock or state.
Discard unordered snapshots for cache updates. A command result takes
precedence over an earlier snapshot: CONTROLLER_INHIBITED establishes 1;
INTERNAL invalidates cached readiness but does not by itself prove inhibition.
While state is 1 or readiness is unknown, withhold normal commands and
obtain a fresh operational snapshot before resuming. State 0 is not a
guarantee about a later command and never releases a SYNC quarantine.

The [shared combination rule](#discovery-rules-for-both-families) includes
ten-bit probing when bits 0 and 2 are advertised, and ten-bit write-read
when bits 0 and 1 are advertised.

**Extension policy:** In `(0,0)` accept only defined value zero or one at
offset 46 and reject nonzero offsets 47..62. In a released major, a later
minor MAY assign offsets 47..62 to optional
information only. Interpret assignments by the version advertised in
the Device Identity report. A device sends zero in unassigned bytes. Hosts reject
nonzero unassigned bytes for known versions and ignore the entire area
for a newer compatible minor. No extension may change the meaning, limits
or safe use of the base fields. The rate table never extends into this area.

### I²C channel configuration

The clock is the only host-mutable INFO field; `controller_state` is
maintained by the adapter. Read both with GET_REPORT.
To change the clock, use the mandatory SET_CONFIG command with exactly two
little-endian bytes at body offset zero. Reject wrong lengths with MALFORMED.

* Zero is INVALID; an unadvertised nonzero
  clock is UNSUPPORTED. Do not round. General-purpose channels SHOULD
  offer 100 and 400 kHz; 1000 kHz is optional. These are not defaults.
  Advertise only rates the board and controller can support within the
  applicable Standard-mode, Fast-mode or Fast-mode Plus electrical and
  timing limits. High-speed and Ultra Fast-mode are outside this profile.
  The clock field is a nominal selection, not a measured frequency.
  Advertised rates describe the controller and adapter, not the attached
  bus. The system integrator and host are responsible for choosing a rate
  compatible with the complete active electrical bus, including unaddressed
  targets, pull-ups, capacitance and intervening multiplexers.
* Firmware MUST select an advertised rate on initialization and after USB
  reset or reconnect. There is **no protocol default**. A local controller
  reset MUST restore the last committed rate before the channel becomes
  operational. Hosts MUST verify the INFO clock against the rate list and
  each successful SET_CONFIG echo against the request.
* Serialize configuration with transfers under the same exclusive owner.
  SET_CONFIG commits atomically before OK; rejected settings leave the
  previous value unchanged. It generates no bus traffic or flash writes.
  Each transfer uses the committed clock through STOP or abort. Hold the
  channel lock from checking the shared clock through validation of
  the dependent transfer result. All target handles on one channel
  MUST share one verified clock cache; skip SET_CONFIG when it matches.
* [INFO reads](#i²c-info-capabilities) started after OK MUST reflect
  the committed change until another change or reset.
  Invalidate the cached clock on uncertain completion or ownership loss.

Example: send `90 01` to select 400 kHz. Success returns `90 01`.

### I²C payload sizing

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

Devices and hosts MUST reject an impossible execution budget. At the
slowest advertised `rate_khz`, require
`operation_ms * rate_khz >= 9 * (w + r + address_bytes)` for every
supported maximum transfer. Use at least 32-bit arithmetic. Check write
and read separately and both maxima together if combined is advertised.
For seven-bit addressing count one address byte per phase. For ten-bit
addressing count two for write, three for read or combined. This nominal
clocking minimum is necessary but not sufficient: firmware MUST also
allow for clock tolerance, bus timing, scheduling and safe cleanup
within the [execution deadline](#ownership-timing-and-recovery).

**Timing example (non-normative):** A seven-bit combined transfer at
100 kHz with 258 write and 256 read bytes needs `9 * (258 + 256 + 2)`
clocks, or 46.44 ms before START/STOP timing, stretching, scheduling and
cleanup. Budget for the slowest advertised rate under concurrent load.

`operation_ms` is a channel-wide upper bound, not a per-target guarantee
that a particular amount of clock stretching will be tolerated. This
profile has no per-request device timeout. A host MAY impose a shorter
local wait, but a local timeout or cancellation after submission does not
abort the bus operation or establish its result; apply the shared
[unknown-completion rules](#ownership-timing-and-recovery).
The host-visible value bounds the complete result, not a particular instant
at which the controller must initiate abort.

#### Shared I²C payload buffer (non-normative)

Each independent channel can reuse one `max(max_write, max_read)` byte
buffer for both phases (258 bytes at the recommended capacities). Keep
the request fields and progress counters separate from the payload.

1. Start each transfer with zero valid receive bytes. A write-only transfer
   returns no data, not a buffer of zeros or an echo of `tx`.
2. Before a read, clear the entire receive area (`max_read` bytes) to zero.
   For write-read, wait until the write succeeds and the controller and DMA
   have released `tx`. Clear before reception starts, without inserting a
   STOP. This approach requires a controller and driver that permit the
   necessary work between phases without violating bus timing or stretching
   beyond an applicable limit. Use separate storage if they cannot.
3. Fill the buffer from offset zero with actual bus data. Only a successful
   read of all `r` bytes makes them available as response data. Never use
   initialization zeros to complete a short read. Retain the result until
   the transport no longer needs it.

### I²C master

Send these commands as Output reports `RID` and receive their results as
Input reports `RID`. Offsets below are relative to the **request body**: they do not
include the [core header](#core-messages) or [HID framing](#fragment-layout).
Counts are unsigned 16-bit little-endian data-byte counts.

#### I2C_TRANSFER `0x15`

One request describes one complete transaction to a single target.

| Offset | Size | Field | Meaning |
| ---: | ---: | --- | --- |
| 0 | 2 | `target` | Bit 15 selects ten-bit addressing; bits 14..10 reserved; bits 9..0 unshifted address |
| 2 | 2 | `w` | Number of bytes to write |
| 4 | 2 | `r` | Number of bytes to read |
| 6 | `w` | `tx` | Write data in bus order; absent if `w=0` |

The request body is exactly `6 + w` bytes. Success returns exactly `r`
bytes actually received in bus order (empty for a write or probe). Never
return stale bytes or pad a short read to success. See [Results](#results).

| `w` | `r` | Operation | Bus sequence (`S` START, `Sr` repeated START, `P` STOP) |
| ---: | ---: | --- | --- |
| >0 | 0 | Write | S, address-write, w bytes, P |
| 0 | >0 | Read | S, address-read, r bytes, P |
| >0 | >0 | Write-read | S, address-write, w bytes, Sr, address-read, r bytes, P |
| 0 | 0 | Address probe | S, address-write, P |

Write-read requires feature bit 1. If absent, return UNSUPPORTED; never
substitute two separate transactions.

Probing requires feature bit 2, otherwise return UNSUPPORTED without
bus activity. Acknowledge success only if the target ACKs the complete
write address and STOP succeeds. An address NACK returns ADDRESS_NACK
with both progress counts zero after normal cleanup. Ten-bit probes also
require bit 0. Hosts MUST request probes only by explicit caller intent,
never during discovery or as a fallback. Even an address phase can have
side effects. Do not substitute a dummy data byte.

For every operation, report OK only after all required address phases are
ACKed, all requested write bytes are ACKed, all requested read bytes are
received, the final read byte is NACKed when applicable, and the controller
completes STOP without an unresolved controller error. OK does not mean a
target has finished internal processing, such as an EEPROM write cycle.
The host remains responsible for target-specific readiness and timing.

For the [register-read example](#one-transaction),
using seven-bit addressing, the request body is:

| Offset | Bytes | Meaning |
| ---: | --- | --- |
| 0 | `50 00` | Seven-bit target `0x50` |
| 2 | `01 00` | Write one byte |
| 4 | `02 00` | Read two bytes |
| 6 | `10` | Register byte to write |

The full report, including header, transaction ID and padding, is shown in
the [wire example](#read-register-0x10-on-i²c-0-address-0x50).

#### I²C bus rules

With bit 15 clear, require address `0x08..0x77` (reserved ranges excluded).
With bit 15 set, require feature bit 0 and address `0..0x3ff` (for example,
`0x2ab` encodes as `ab 82`). The field contains no R/W bit.
Require `w <= max_write` and `r <= max_read`.
Apply the committed clock before START. Honour target clock stretching
until the [abort cutoff](#ownership-timing-and-recovery).

**Choose the acquisition path.** Feature bit 3 means the adapter can
reliably track third-party START/STOP and arbitration; it does not describe
the wiring. The system integrator establishes whether the physical bus is
single-master or shared. Use timed acquisition only when the board
configuration guarantees a single master. Otherwise, including unknown
topology, use monitored acquisition. If monitoring is required but bit 3
is absent, the host MUST refuse access locally and the adapter MUST reject
an injected request with BUS_BUSY. An exclusive HID open and SET_CONFIG
do not establish physical bus ownership.

**Establish idle history.** Tracking can be trusted only while continuously
active. At startup or after tracking is lost (for example during sleep or
peripheral disable), discard cached idle. In monitored mode, do not treat
high lines alone as evidence of idle: wait for an observed STOP, or for a
documented system reset that the adapter observes while tracking and that
quiesces every bus master before any can restart. USB reconnect, local
controller reset and a long high data bit are not such evidence. Until
there is evidence, return BUS_BUSY without START; a shared bus may require
coordinated initialization. In the single-master path, both lines high
begin qualification without a prior STOP.

**Qualify and start.** After unknown history, require both lines
continuously high for the applicable I²C bus-free interval and then a guard
of `max(50, ceil(1000 / min_rate_khz))` microseconds, using integer
ceiling and the slowest advertised rate. Every STOP during this initial
qualification restarts the full interval. A peer START cancels the current
acquisition attempt: return BUS_BUSY without START, keep tracking, and
require a later request to qualify after the next STOP. Once qualification
completes and tracking remains continuous, each later ordinary STOP requires
only the bus-free interval. A repeated START does not insert or restart a
bus-free interval.

If a known STOP's bus-free interval is still running, wait only for its
remaining time. Never wait for another master to finish: if it owns the
bus, the required monitoring or idle evidence is missing, a line is low,
or qualification cannot finish before the abort cutoff, return BUS_BUSY
without START. Process line events before timer expiry and recheck
immediately before driving START. Include worst-case initial qualification,
the maximum transfer and cleanup in the advertised `operation_ms` budget.

| Condition | Result |
| --- | --- |
| Another master owns the bus, required monitoring or idle evidence is absent, or SDA or SCL is low | BUS_BUSY; no START |
| Acquisition qualification is interrupted or cannot finish before the abort cutoff | BUS_BUSY; no START |
| Known STOP, but its bus-free interval has not elapsed | Wait for the remaining interval; if it cannot finish before the abort cutoff, return BUS_BUSY without START |
| Clock stretching stalls progress until the abort cutoff | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| Arbitration is lost after START | ARBITRATION_LOST; release lines without STOP |
| STOP stalls until the abort/cleanup cutoff | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| STOP fails for an unclassified controller reason | BUS_ERROR if cleanup establishes a safe state; otherwise INTERNAL |

For a STOP failure during cleanup after an earlier bus failure, retain the
first failure if cleanup establishes a safe state; unsafe cleanup takes
precedence as INTERNAL. The cutoff reserves cleanup time within the
advertised execution deadline.

Seven-bit address phases send `(address << 1) | direction` (write 0,
read 1). Ten-bit address-write sends `11110 A9 A8 0` then `A7..A0`;
standalone ten-bit read first sends that write address then Sr. Ten-bit
address-read after Sr sends only `11110 A9 A8 1`.

Require target ACK after every address and written octet. On NACK abort;
report ADDRESS_NACK or DATA_NACK only for a confirmed phase. If the
controller cannot classify a failure, including a NACK of unknown phase,
return BUS_ERROR with confirmed or unknown [progress](#results), never
guess. Unsafe cleanup still takes precedence. Never start the second
phase after failure.
The master ACKs all but the last received byte and NACKs the last normally.
No intermediate STOP, other command or automatic retry is permitted.
On failure attempt STOP if still in control and possible, never after
arbitration loss.
Apply the result table above to any timeout, failure or abort. Firmware owns
controller cleanup; physical bus clearing is board-specific. Avoid
unsolicited recovery clocks on shared buses.

At initialization and after an abort, a controller is safe to resume
only when any old operation
cannot generate further bus activity, its DMA and other hardware work have
stopped, and late completions cannot modify the channel or produce an old
response. The controller must have released its SDA and SCL drives; this
does not require another master or a stuck target to release the physical
lines. If these conditions cannot be established, return INTERNAL for the
operation that encountered the failure and inhibit further transfers.
Subsequent I2C_TRANSFER and SET_CONFIG requests return CONTROLLER_INHIBITED
after normal request validation; the submitted operation does not start.
No OHBP command clears inhibition. Only successful local initialization,
cleanup or documented controller reset establishing all these conditions
can clear it. Publish the transition in [INFO](#i²c-info-capabilities).
Recheck bus availability separately; clearance does not undo prior effects.

This profile does not define a portable bus-clear command and does not
permit an automatic bus-clear sequence. Clocking a stuck target is an
electrical recovery policy, not command completion, and may disturb another
master or a target's state. Board firmware MAY provide an explicit
implementation-specific recovery path outside OHBP, but it MUST NOT be
triggered by an OHBP transfer, SET_CONFIG, SYNC, reset or retry. A device
must otherwise remain inhibited until independent recovery establishes the
safe-resume conditions. A future profile may add a separately advertised,
explicit recovery command only with defined electrical effects, authorization
and target-safety requirements.

#### I2C_SYNC `0x14`

SYNC is a mandatory **per-channel ordering barrier**. Use it after an
uncertain exchange or unclean handoff on this I²C channel only. It never
accesses the peripheral, resets the adapter or changes another channel's
state, deadlines or ability to execute. It cannot establish whether a lost
transfer took effect.

On acquiring ownership, assume an **unclean handoff** unless the host
can verify a fresh reset with no intervening owner or a clean release
with all I/O and responses drained. An exclusive open alone is not proof.
After an unknown handoff the first command MUST be SYNC, not SET_CONFIG
or TRANSFER. A continuing clean session needs no per-transfer handshake.

| Body | Offset | Size | Value |
| --- | ---: | ---: | --- |
| Request | 0 | 8 | Fresh opaque token, never reused while an old reply could survive |
| OK response | 0 | 8 | Exact token echoed in the same byte order |

1. **Host:** Quarantine this channel and establish exclusive ownership of
   it. Stop normal submissions. Cancel and join old host I/O for this
   channel, ensuring no old Output report can arrive after SYNC and no
   prior reader can consume its reply. Verify the adapter, version, report
   sizes and static capabilities. If ordering or ownership cannot be
   guaranteed, remain quarantined.
2. **Host:** Keep reading the interface's Input reports throughout the
   procedure and discard every report for this channel that is not the
   expected echo. Send SYNC with a new ID and fresh token using ordinary
   framing. Apply one finite overall deadline covering prior execution,
   draining and the entire handshake.
3. **Device:** While the channel is in Validate, Execute or Respond, its
   Output reports are discarded (see the
   [state machine](#per-channel-state-machine)), so a SYNC sent before
   earlier work finishes produces no reply. Finish or safely abort that
   work within its existing budget and deliver its response first. In
   Receive only, a valid first SYNC fragment (offset zero, valid request
   header, version, ID, length eight and padding) replaces an unfinished
   assembly on this channel without dispatching or replying to that
   assembly. Apply normal assembly and validation to SYNC, including
   duplicate-ID checks.
4. **Device:** Return OK only after all earlier work is quiescent and no
   old callback or report can follow the echo. If cleanup cannot guarantee
   this, return INTERNAL and inhibit transfers until safe. An already
   inhibited channel rejects SYNC during validation, before the barrier.
   Even a successful barrier does not establish physical bus idle.
5. **Host:** Discard stale reports until a complete, valid OK response
   matches this channel's report ID, version, command, transaction ID
   **and token**. Discard stale fragmented echoes as complete messages,
   never mixing fragments across message boundaries. If no echo arrives
   within `operation_ms` plus delivery margin, the attempt may have been
   discarded: send a new attempt with a fresh ID and token, within the
   overall deadline. A matching DUPLICATE is not success: stay isolated
   and use a new ID and token for any new attempt. Only after OK start a
   fresh INFO Feature read and require a valid state-0 snapshot before
   resuming transfers. SYNC preserves the committed clock. A read started
   before the echo cannot resolve a lost SET_CONFIG reply. On error,
   failed readback (including state 1) or overall deadline expiry, fail
   locally and keep the channel isolated. Do not declare synchronization,
   reset the adapter implicitly or replay the old transfer.

Apply the [normal ID rules](#ownership-timing-and-recovery) to SYNC,
including rejection for inhibition. An error has no token and cannot
establish a barrier.

**Token allocation:** Treat the eight-byte token as a nonce scoped to the
physical adapter and channel. Generate it with a cryptographically strong
random source, or use a broker or durable counter that guarantees a
device-and-channel-specific namespace. A `device_uid` alone is insufficient:
it can be absent or duplicated. An exclusive open does not establish token
history. A random collision is possible but negligible for 64 random bits
relative to the finite number of stale reports one channel can retain. The
transaction ID, command and protocol version also participate in response
correlation. Never reuse a token that may still identify a stale reply.
If freshness or required I/O fencing cannot be guaranteed, remain
quarantined.

A coordinated, confirmed reset or disconnect and fresh enumeration is the
last resort; it affects sibling channels and does not resolve prior bus
effects. After a confirmed reset with no intervening owner, the fresh-reset
rule above applies. Reopening, process exit or an unverified reset does not
prove that old replies were removed.

**Portability limitation (non-normative):** For each OS, backend and adapter,
per-channel ownership, cancellation and joining of old I/O, continuous
Input reading while Output is submitted, and fragmented echo delivery must
be demonstrated. A backend that cannot provide these operations cannot claim
to synchronize an unclean I²C handoff; it MUST remain quarantined. This is
a transport limitation, not permission to weaken token or I/O correlation.

For example, after losing the response to ID 5 on I²C 0, keep draining
Input reports `0x10` and send SYNC ID 6 with body
`01 02 03 04 05 06 07 08`. An old ID 5 result is not the barrier. After
the matching echo, read Feature `0x10` without consuming ID 7. I²C 1 and SPI continue without rediscovery.

## SPI channels

SPI channel `i` uses **report ID `0x30 + i`** for its Output requests and
Input responses; it has no Feature report. Check `i < spi_count` in
[Device Identity report](#device-identity-report-0x01), then send the `INFO` command
(`0x01`) to discover supported modes, bit order, speeds, transfer limit and
per-select polarity. The [SPI INFO layout](#command-0x01-info) defines the
exact fields; the SPI-specific values are defined below. SPI commands are
`0x01` INFO and `0x20` exchange.

### SPI INFO capabilities

Feature bit 0 advertises LSB first; bits 4, 5, 6 and 7 advertise modes 0,
1, 2 and 3, respectively. At least one mode MUST be advertised; other
feature bits are reserved. `max_exchange` and `cs_count` MUST be positive;
`max_write` and `max_read` MUST be zero. SPI exchange is mandatory.
SPI mode 0 is not implied; MSB first is always supported.

Bit `i % 8` of `cs_high[i / 8]` (integer division) is 1 for active-high
select `i`, 0 for active-low. Unused high bits MUST be zero.

### SPI master

Send the exchange request and receive its result using the channel's
report ID. Offsets are relative to the request body, excluding the core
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
on I²C channel 0 (report ID `0x10`), the host does the following:

1. Read Feature report `0x01` (Device Identity) and check `i2c_count ≥ 1`.
2. Assuming verified clean ownership, read Feature report `0x10` (I²C 0
   INFO). Confirm write-read support and check the current clock. If
   needed, select an advertised rate with SET_CONFIG.
3. Send `I2C_TRANSFER` (`0x15`) as Output report `0x10`, specifying
   address `0x50`, one write byte `0x10` and a read length of two bytes.
4. Receive the result as **Input report `0x10`**. On success it contains
   exactly two bytes. On error, inspect the status instead.

The adapter performs one complete bus transaction:

```text
START → address 0x50 + write → 0x10 → repeated START
      → address 0x50 + read  → two bytes → STOP
```

The report ID selects the channel; `0x50` selects the peripheral on that
bus. See the [complete encoded exchange](#read-register-0x10-on-i²c-0-address-0x50).

These examples use an adapter with two I²C and two SPI channels and
64-byte reports. `+ N zeros` means append exactly N zero bytes. The first
byte of every report is its report ID.

| Channel | Report ID | Discovery |
| --- | --- | --- |
| I²C 0 | `0x10` | Feature `0x10` |
| I²C 1 | `0x11` | Feature `0x11` |
| SPI 0 | `0x30` | Command `0x01` in Output `0x30` |
| SPI 1 | `0x31` | Command `0x01` in Output `0x31` |

To access `0x50` on I²C 1 instead of I²C 0, use report ID `0x11` instead
of `0x10`. The address bytes stay `50 00`. To change from CS 0 to CS 1 on
SPI 1, keep report ID `0x31` and change `cs` and, if needed, the expected
polarity flag.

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

For the channel examples below, vertical bars separate HID framing, the
core header and the body.

### Discover SPI 1

Send INFO with transaction ID 1 as Output report `0x31`. The device
returns the `spi-mixed-selects-discovery` fixture as Input report `0x31`.
No peripheral clocks are generated.

```text
OUT 31 01 00 00 00 | 4f 48 42 50 00 00 00 01 01 00 00 00 00 00 | + 45 zeros
IN  31 01 00 00 00 | 4f 48 42 50 00 00 01 01 01 00 19 00 00 00 | 02 01 f4 01 e8 03 f1 00 00 00 00 00 20 00 02 02 40 42 0f 00 80 84 1e 00 02 + 20 zeros
```

Input bytes 19 and 20 are `02 01`: SPI, channel 1, matching report ID
`0x31`. Body offsets 14 and 15 advertise two speeds and two selects. Speed
indices 0 and 1 mean 1 MHz and 2 MHz. The final body byte `02` means CS 0
is active-low and CS 1 is active-high. Firmware is reported in the Device Identity report.

### Exchange two bytes on SPI 1, CS 1

Keep report ID `0x31`. Use transaction ID 2, speed index 1, mode 3, flags
`03` (LSB first, active-high), CS 1 and two data bytes. The response
contains `00 ef` in receive order.

```text
OUT 31 02 00 00 00 | 4f 48 42 50 00 00 00 20 02 00 08 00 00 00 | 01 03 03 01 02 00 9f 00 + 37 zeros
IN  31 02 00 00 00 | 4f 48 42 50 00 00 01 20 02 00 02 00 00 00 | 00 ef + 43 zeros
```

### Read register 0x10 on I²C 0, address 0x50

Read I²C 0 INFO, Feature report `0x10`:

```text
GET_REPORT Feature 10:
10 02 01 20 00 20 00 20 00 f4 01 e8 03 64 00 64 00 + 47 zeros
```

After the report ID `10`, the data bytes describe an operational channel
(`controller_state` at offset 46 is zero) supporting write-read, 32 bytes
in each direction and one clock. `clock_khz` at offsets 12–13 gives the
current 100 kHz setting (`64 00`); `speeds` at offsets 14–15 lists that
same rate as supported. This is a single-master installation. No configuration command is needed.
Transaction `0x1234` writes one register byte, issues a
repeated START and reads two bytes without releasing the bus.

```text
OUT 10 34 12 00 00 | 4f 48 42 50 00 00 00 15 34 12 07 00 00 00 | 50 00 01 00 02 00 10 + 38 zeros
IN  10 34 12 00 00 | 4f 48 42 50 00 00 01 15 34 12 02 00 00 00 | ab cd + 43 zeros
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

**Open the adapter's OHBP HID interface, read the Device Identity report, then use the
desired channel's report ID. Select the peripheral in the command body.**
No transfer body contains a channel number. The [report ID
allocation](#report-id-allocation) is required for this OHBP profile; it is
not a globally unique USB assignment. Report IDs outside it are reserved
for future revisions, and hosts MUST NOT infer functionality from them.
See [Extending OHBP](#extending-ohbp).

Every adapter MUST expose exactly one OHBP HID interface with one
top-level Application collection, Usage Page `0xFF00`, usage `0x0001`.
The Device Identity report is not a bus channel and MUST NOT access peripherals.
Every channel command and its response MUST use the same report ID: the
host sends Output report `0x10 + i` and receives Input report `0x10 + i`
for I²C channel `i`, and likewise `0x30 + i` for SPI channel `i`.

### Addressing a bus

The host route is **(physical adapter, report ID)**. Each family permits at
most 16 channels; hardware may support fewer.

1. Enumerate candidate HID interfaces with Usage Page `0xFF00` and usage
   `0x0001`. These values are shared with other products, including
   PicoUart, so validate the Device Identity report rather than assuming identity.
2. Read and validate [Device Identity report](#device-identity-report-0x01), its
   protocol version and channel counts, and the report sizes declared by
   the [report descriptor](#usb-hid-binding).
3. Establish ownership of the channel and read [I²C Feature
   INFO](#i²c-info-capabilities) or send the [SPI INFO
   command](#command-0x01-info). Check the I²C INFO report ID or the SPI
   bus type and channel ID against the selected report ID before bus access.
4. Use that report ID for every fragment of the transfer and its reply.
   Verify the [I²C clock](#i²c-channel-configuration) or select an SPI speed
   index. Put the I²C target at request body offset 0 or the SPI
   chip-select index at offset 3. Neither is a channel number.

See the [wire examples](#wire-examples) for concrete bus operations.

## Core messages

An OHBP **channel** is one independently addressable controller with its
own discovery data, request state and deadlines. The report ID selects the
channel; a target address or chip select does not create another channel.
These core messages, transaction IDs and state machine apply only to bus
channel commands. Feature reports do not use them.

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
and transaction ID. The report ID and transaction ID together identify a transaction
within the current exchange. A VERSION response MUST
use the device's supported major/minor version while echoing the command and
ID. Hosts MUST accept a response with a different version only when its
status is VERSION; they MUST reject other mismatched responses.

The current protocol design uses major/minor `(0,0)`. This fixed value
identifies the unversioned design profile, not a `0.0.0` release or a
revision of this document. It cannot distinguish incompatible design edits.
Draft peers MUST pin the same specification source revision when testing
interoperability; matching `(0,0)` alone is not a compatibility claim
between draft implementations. No draft implementation may claim released
compatibility.
The host reads the Device Identity report first. Its version identifies the
device's highest supported protocol version. For `(0,0)`, the host MUST
support exactly that profile. A channel request with an unsupported version
gets VERSION in the device's supported envelope, echoing command and ID.
Hosts MUST stop on VERSION or a mismatched response; do not guess a layout.

For released versions, a new minor adds compatible functionality. Devices
MUST implement every earlier minor of that major, including the exact old
layouts, limits on feature bits and error meanings. For a released version,
the host MUST select its highest supported minor no greater than the
advertised minor of the same major, or fail before opening a channel if no
such profile exists. Use that selected version in every core request.
Never negotiate on a bus operation. The Device Identity and I²C INFO Feature
report layouts and reserved-zero rules remain unchanged within a major
version except for the [I²C extension area](#i²c-info-capabilities).
Incompatible changes require a new major; protocol release patch
numbers do not affect wire behaviour.

### Commands and discovery

SPI INFO is defined below; other command layouts and success responses
are owned by the [I²C](#i²c-master) and [SPI](#spi-master)
sections. See [Results](#results) for errors.

### Command 0x01 INFO

This command is mandatory on SPI channels only and returns the channel type, index,
capabilities and all speeds in one exchange. Its request body is empty.
No peripheral access or separate configuration request is needed.
Offsets below are relative to the response body:

| Offset | Type | Field and meaning |
| --- | --- | --- |
| 0 | u8 | `bus_type`: `0x02` SPI |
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
IDs MUST equal the channel number `i` of the report ID `0x30 + i` that
carried the request. Adapter-wide ID and firmware version are reported only
by [Device Identity report](#device-identity-report-0x01).

Rates MUST be positive and strictly increasing. SPI transfers select a
zero-based index below `speed_count`.

### Discovery rules for both families

Capabilities MUST remain constant for a given profile until reset or
disconnect. Hosts SHOULD cache validated capabilities for the open channel
session. The [I²C clock](#i²c-channel-configuration) and controller state
are live state, not capabilities.
Never substitute another setting.
Actual clock tolerance is implementation-specific and MUST be documented.
All advertised combinations MUST work within the stated limits, subject to
runtime errors.

The [I²C](#i²c-info-capabilities) and
[SPI](#spi-info-capabilities) sections define family-specific feature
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

Status values `0x0b..0x0f` are unassigned and MUST be treated as protocol
errors. They are reserved for later pre-execution conditions, not for
implementation-specific reuse.

CONTROLLER_INHIBITED is an I²C result only. A SPI command or any command on
a non-I²C channel carrying that status is an impossible response and MUST
fail locally as a protocol error. The I²C validation table below defines
which commands may return it.

Errors `0x01..0x0a` have empty bodies and do not execute the submitted
operation (an earlier duplicate may have executed). `0x10..0x14` carry
`sent:u16, received:u16` only. Counts are confirmed complete data bytes,
excluding addressing, counting only ACKed writes on I²C and complete pairs
on SPI (equal counts). Use `0xffff` for an unknown count; otherwise never
exceed the request. No partial read data is returned. INTERNAL and
CONTROLLER_INHIBITED are empty. CONTROLLER_INHIBITED proves the submitted
operation did not start, but says nothing about any earlier operation
or the current physical bus state. INTERNAL from an
operation that entered execution remains uncertain and can include partial
cleanup.
Even zero counts do not prove absence of side effects. Unknown statuses
are protocol failures, never success. Hosts MUST reject impossible results
(for example DATA_NACK on SPI, unequal SPI counts or received bytes on a
write). Unknown counts apply only to directions used by the operation.

After the binding's discard, framing and immediate size rules, validate in
this order, stopping at the first failure:

1. Envelope (request status and reserved byte zero), then protocol version.
2. Immediate duplicate ID, then command assignment, then channel family.
   A known command for a different family returns UNSUPPORTED.
3. Exact body shape including embedded lengths, then reserved bits
   (MALFORMED). An unknown command has no assumed body layout.
4. Enum ranges, address, select, nonzero SET_CONFIG clock and positive
   SPI length (INVALID), then advertised modes, optional features, flags,
   polarity and speed setting
   (UNSUPPORTED), then data maxima (LIMIT).
5. For I2C_TRANSFER, SET_CONFIG and I2C_SYNC, return CONTROLLER_INHIBITED
   when the channel remains inhibited, after completing steps 1 through 4.
   For I2C_TRANSFER, then check bus acquisition (BUS_BUSY) and execute once.
   Only execution can produce bus progress. Report the first bus failure;
   if cleanup cannot establish a safe controller state, return INTERNAL and
   inhibit the channel. For I²C see the
   [safe-resume conditions](#i²c-bus-rules).

For ARBITRATION_LOST, report `sent` and `received` using the same
confirmed-complete-byte rules as other execution errors: count ACKed I²C
write bytes and complete received bytes, excluding addressing and an
incomplete current octet. Use `0xffff` for a used direction whose count
cannot be established. Arbitration loss never generates STOP; releasing
the controller drive is the required cleanup action.

The result of CONTROLLER_INHIBITED confirms only that this request did not
execute. It does not reset transaction state, clear inhibition, authorize a
retry of an uncertain earlier request or permit a later command to skip
normal ownership and synchronization.

Draft `(0,0)` peers MUST use the same source revision when relying on this
status. An implementation built before assignment of `0x0a` is not
compatible with an implementation that emits CONTROLLER_INHIBITED.

## USB HID binding

The descriptor MUST use the [report IDs and usages](#report-id-allocation)
and the [HID interface assignments](#hid-interface-reference), with exactly
one top-level Application collection. It MUST declare Feature report `0x01`,
and for each advertised channel exactly the reports in the allocation table:
Output, Input and Feature for I²C, Output and Input for SPI. Hosts MUST
verify that the descriptor, Device Identity counts and channel INFO agree;
descriptor values do not authenticate a device. Hosts SHOULD require user
selection or trusted configuration before bus access and MUST NOT identify
OHBP devices by VID/PID alone. Implementers must use USB identifiers they
are entitled to use.

The OHBP interface has one interrupt IN and one interrupt OUT endpoint,
shared by all channels. Feature reports use the default control endpoint.
USB interface numbers, paths, VID/PID and strings are transport metadata,
not channel numbers. Every Output report has one size `R_out` and every
Input report one size `R_in`, each including the one-byte ID; the two sizes
MAY differ, but all channels share them. Feature reports `0x01` and
`0x10 + i` each have 63 data bytes. Normalize host API prefixes exactly
once. The descriptor's Report Count counts **data bytes excluding the ID**
for Report Size 8.

A report ID is a HID global item, so it applies to every following main
item until changed. This template declares an adapter with one I²C and one
SPI channel and 63 data bytes in each direction (hex):

```text
06 00 ff 09 01 a1 01        Usage Page 0xFF00, usage 0x0001, Application
15 00 26 ff 00 75 08        bytes 0..255, 8-bit fields
85 01 09 04 95 3f b1 02     report 0x01: Device Identity Feature
85 10 09 02 95 3f 91 02     report 0x10: I²C 0 request Output
      09 03 95 3f 81 02     report 0x10: I²C 0 response Input
      09 05 95 3f b1 02     report 0x10: I²C 0 INFO Feature
85 30 09 02 95 3f 91 02     report 0x30: SPI 0 request Output
      09 03 95 3f 81 02     report 0x30: SPI 0 response Input
c0                          end collection
```

Add one `85 RID` group per additional channel. Usages are `0x02` request,
`0x03` response, `0x04` Device Identity and `0x05` I²C INFO; the report ID,
not the usage, identifies the channel.

Baseline recommendation: `R_out=R_in=64`, one report per 64-byte
full-speed interrupt packet with suitable endpoints. This is **not**
a universal HID limit. Use the actual Report Count (wider item if needed)
and endpoint configuration. Each direction permits `19 <= R <= 65535`
subject to USB speed, stack and host limits. Larger reports may require
multiple packets; verify them separately. Never derive report size from
packet size.

Hosts MUST establish the usage and the Feature report size before reading
the Device Identity report. Before channel discovery, establish all required report
sizes and ownership. If the backend cannot do so or cannot deliver the
required reports, fail locally rather than guessing sizes or silently
changing transfer paths.

### First report byte map

Offsets here count the report ID as byte 0. The map applies to the first
report in either direction. All multibyte numbers are little-endian.

| Report offset | Size | Field | Value |
| ---: | ---: | --- | --- |
| 0 | 1 | Report ID | Channel report ID, `0x10 + i` or `0x30 + i`, in both directions |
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
respectively 65515, 65521 and 65515 data bytes before device limits.
For each report take `min(C,T-offset)` bytes, then require all remaining
bytes zero. Next offset is previous offset plus bytes taken. End exactly
at T; no terminator, no packing two messages, no empty final fragment.
At baseline C is 59. Padding is not part of the core body.

**Efficiency guidance (non-normative).** A body of `B` bytes takes
`ceil((14+B)/(R-5))` reports in its direction. At 64 bytes, one Output
holds 39 I²C write or SPI bytes; one Input holds
45 read bytes. A one-speed SPI INFO body with up to eight selects is
21 bytes and fits in one Input. Use one combined command
for a register read and one full-duplex exchange for command, dummy clocks
and data under one select. Send successive fragments without per-fragment
acknowledgements; a successful transfer has only one OHBP result.
Queue USB I/O independently of controller work. Measure round-trip latency
and sustained payload rate separately from the nominal peripheral clock.
Compare report counts and latency at 1, 39, 40 and 258 write bytes and
1, 45, 46 and 256 read bytes, where supported, using both the baseline
and other descriptor sizes. Also measure buffer clearing and repeated-START
timing on controllers that share storage. These are measurement targets,
not performance claims or reasons to change the current wire format.

Route each Output or Input report by its report ID to that channel's
assembly; fragments of different channels never mix. Require the exact
report size for the direction, the core `kind` expected for the direction,
matching nonzero outer and inner IDs, contiguous offsets strictly below T
and unchanged ID throughout. Discard wrong-size reports and reports whose
ID is not an advertised channel before inspecting offsets.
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

### Per-channel state machine

Each channel runs this state machine independently. It applies to channel
commands, not Feature reports.

| State | Event | Required action and next state |
| --- | --- | --- |
| Idle | Valid first slice | Start assembly; go directly to Validate if complete, otherwise Receive |
| Receive | Next valid slice | Advance offset; remain in Receive or enter Validate at T |
| Receive | Valid first I²C SYNC slice on I²C, before conflict handling | Replace partial assembly; Validate if complete, otherwise Receive |
| Receive | Conflict, bad padding or gap expiry | Clear assembly; Respond with the framing error for the original identifiable request, otherwise return to Idle |
| Validate | Otherwise valid I²C SYNC while inhibited | Record ID on entry to Respond; return CONTROLLER_INHIBITED without entering the barrier |
| Validate | Other complete message | Apply validation order; Respond on error, INFO, completed I²C configuration or SYNC barrier; enter Execute for transfers |
| Validate, Execute, Respond | Output report for this channel | Discard it without a response, ID record or state change |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
| Respond | Final Input delivered to the USB host | Release response state and return to Idle |
| Any | USB reset or disconnect | Invalidate pending work and reports; apply reset rules below |

Discard rules above leave the state unchanged unless an abort is specified.
An identifiable bad first slice requiring an error enters Respond directly.
Because the OUT endpoint is shared, the device MUST NOT withhold or stall
it because one channel is busy, and MUST NOT replace the current result,
queue another command or dispatch it in parallel on that channel. Hold a
pending response until delivered or reset; do not abandon it on an
execution timeout. Other channels MUST remain serviceable, and Input
reports of different channels MAY interleave.

### Ownership, timing and recovery

* One host owner and one outstanding normal request per bus channel. Hosts
  MUST serialize requests through the last response fragment on that
  channel, except for [I²C recovery](#i2c_sync-0x14). Because all
  channels share one HID interface, an exclusive OS open claims the whole
  adapter and cannot isolate one channel. Typically one process or broker
  owns the adapter handle, demultiplexes Input reports by report ID and
  assigns each channel to one client. Several handles MAY share the adapter
  only if the backend delivers every Input report to every handle and the
  holders coordinate channel ownership; this is not portable. If ownership
  cannot be established, fail locally. Concurrent uncoordinated use of one
  channel is unsupported.
* Channels MUST maintain separate request
  assembly, response state, transaction-ID history and deadlines. A device
  MUST permit simultaneous bus execution on independent controllers; it
  MUST NOT serialize their bus-active intervals solely because of OHBP.
  USB packets and response fragments may be interleaved across channels.
  Expose one channel per independent physical bus, not aliases for the
  same wires. Sharing CPU, memory or DMA is permitted if scheduling meets
  all advertised deadlines under concurrent load. For mutually exclusive
  pin mappings expose only the active configuration until re-enumeration.
  No synchronized starts, cross-channel ordering or atomicity are promised.
  Multiple I²C target addresses or SPI chip selects on one controller use
  that same channel and are serialized; OHBP does not promise concurrent
  transactions on one controller.
* Choose a nonzero initial ID per channel, then increment for each new
  request on that channel, wrapping `65535` to 1. A device retains the
  most recent completed core request ID per channel, including command
  errors, until replaced or reset. Record it on entry to Respond after
  envelope and version checks pass, not for framing failures or VERSION.
  Reject immediate reuse with DUPLICATE
  regardless of payload; do not replay cached data. This is not general
  deduplication. Hosts MUST NOT retransmit an uncertain transfer.
  After a verified clean handoff, the first new I²C command can collide
  with the previous owner's last ID even though the Feature read used no ID.
  If the host receives a complete, validated DUPLICATE matching that first
  new command, it MAY submit that same new command with the next nonzero
  ID; the duplicate result confirms that submission was not executed.
  Permit at most one such fresh-ID submission. A second DUPLICATE is an
  unexpected protocol failure; fail explicitly and quarantine the channel
  rather than looping.
  This does not authorize replay of an earlier uncertain operation. An
  invalid, stale, missing or timed-out reply provides no such assurance:
  quarantine and use the recovery procedure instead. On an initial SPI
  discovery-command collision use a fresh ID on that channel.
* `fragment_ms` is the maximum gap between consecutive fragments of one
  message, measured by the receiver from each accepted non-final report.
  At or beyond expiry discard partial state before processing more input;
  unrelated traffic never extends the deadline. The device sends
  FRAGMENT_TIMEOUT for an identifiable partial request. Hosts fail locally
  on incomplete responses. `operation_ms` bounds execution from complete
  request receipt to result ready, including validation, abort and cleanup.
  The device MUST determine an abort cutoff early enough to reserve worst-case
  abort, cleanup and result preparation within that budget. If an executing
  transfer remains incomplete at the cutoff, abort it; do not wait until the
  result-ready deadline to begin cleanup. Return BUS_TIMEOUT if cleanup is
  safe, or INTERNAL if it is not. For I²C acquisition before START, return
  BUS_BUSY instead when qualification cannot complete before the cutoff.
  Preserve an earlier bus failure as specified by the bus rules. The cutoff
  is not a wire field: the observable contract is a definitive result
  within `operation_ms`, not disclosure of an internal timer. Implementations
  and conformance fixtures MUST exercise that boundary rather than assume a
  universal percentage or fixed reserve. The cutoff may depend on the
  operation. Advertised limits MUST allow nominal maximum transfers to
  finish before it at the slowest supported rate, including applicable
  timing and scheduling overhead. USB delivery and
  host scheduling are extra; hosts SHOULD allow documented margin and
  MUST bound waits. Initial SPI INFO uses a finite implementation-specific
  host deadline covering the entire response, including all fragments,
  because the limits are not yet known. Apply advertised limits only after
  validating that channel's discovery response. For subsequent exchanges budget request delivery,
  `operation_ms` and response delivery separately; never use the fragment
  gap as the deadline for the first result.
* Timeout, disconnect, reset or invalid reply after submission means
  **completion unknown** unless a definitive result was received. USB
  cancellation does not undo a bus action. Surface this separately from
  a reported bus timeout. A valid final error completes the exchange; it
  does not necessarily establish the peripheral's state.
* After uncertain completion or an unclean ownership handoff, quarantine
  the affected channel. Closing a handle, waiting, changing ID or sending
  INFO is **not** a synchronization barrier. For I²C use
  [I2C_SYNC](#i2c_sync-0x14); a failed handshake MUST NOT trigger an
  automatic adapter reset. For SPI, or as a last resort for I²C, stop
  submissions, cancel and drain old host I/O, discard queued reports and
  require a confirmed USB device reset or physical disconnect and fresh
  enumeration before reuse. A reset affects **all** channels: coordinate
  with their owners first; fail locally if a safe reset cannot be established.
  Treat unresolved operations on every affected channel as unknown.
* On USB reset or disconnect, the adapter MUST invalidate all assemblies,
  ID history, queued responses and late driver completions. Abort active
  work safely, release bus resources and restore inactive selects before
  accepting new transfers. Start framing idle; never resume an interrupted
  transfer. If I²C cleanup cannot establish the
  [safe-resume conditions](#i²c-bus-rules), keep that channel's transfers
  inhibited even after reset or reconnect.
  The host MUST reacquire ownership, verify identity, read a fresh Adapter
  INFO and channel INFO, and
  invalidate all old configuration before further transfers. This barrier
  does not undo peripheral effects or authorize replay.


## Extending OHBP

Command allocation is global: `0x01..0x0f` for discovery and management,
`0x10..0x1f` for I²C, `0x20..0x2f` for SPI, `0x30..0xef` for future
assignments. `0x00` and `0xf0..0xff` are reserved. Every unassigned command
returns UNKNOWN_COMMAND; a range is not permission for private reuse.

For a new family, propose a specification change before shipping a binding:

1. Assign a bus type, a report ID range (for example the reserved
   `0x20..0x2F`) and commands. `0x10..0x1F` and `0x30..0x3F` each hold 16
   channels; more channels require an explicit future revision, not
   overflow into a reserved range. Assign a count in the Device Identity report's reserved
   bytes and its version rules before declaring any new report ID. Retain the
   shared interface, envelope, channel ownership, correlation and framing.
   Do not repurpose existing report IDs or feature bits.
2. Define the smallest complete operation with observable start and end
   conditions. For example, a proposed 1-Wire operation could encompass
   reset, presence detection and data slots, not one USB request per edge.
   Keep timing-critical work on the controller.
3. Specify a bounded INFO layout, mandatory baseline, optional features,
   units, limits and invalid combinations. Do not invent chip selects or
   clock indices for a family that has neither. Define how older profiles
   see the channel; unknown report IDs MUST NOT be used as I²C or SPI.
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
* Which host backends deliver every Input report to multiple handles, and
  should a portable broker protocol share one adapter between processes?
* Which report sizes and interrupt OUT paths work across actual host
  backends? Is a SET_REPORT fallback needed?
* Which host backends can guarantee ordered draining and cancellation for
  I²C SYNC across an unclean ownership handoff on a shared interface?
* Which additional timing guarantees merit portable discovery fields?
* Which controllers can establish the specified multi-master bus state and
  implement the optional shared-buffer approach without disrupting timing?

The bus-state, deadline and safe-resume clarifications retain the existing
wire layout and status assignments, but impose behavior that some earlier
draft implementations or multi-master deployments may not satisfy. They
require conformance and platform validation before compatibility is claimed.

## Specification and ownership

This document is the normative OHBP specification. Keep each rule in its
owning section; summaries and examples do not override normative text.

| Section | Owns |
| --- | --- |
| [Report ID allocation](#report-id-allocation) | Report IDs, report types and channel numbering |
| [Device Identity report](#device-identity-report-0x01) | Device Identity Feature report: identity, versions and channel counts |
| [I²C channels](#i²c-channels) | I²C Feature INFO, command layouts, capabilities and bus semantics |
| [SPI channels](#spi-channels) | SPI command layouts, capability bits and bus semantics |
| [Transport](#hid-interface-reference) | SPI INFO command layout, common discovery rules, envelope, HID binding, status, timing and recovery |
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
