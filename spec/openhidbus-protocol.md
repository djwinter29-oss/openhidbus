# OpenHIDBus Protocol (OHBP)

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

I²C channel `i` uses **one page `0x10 + i`, one HID interface**.
Resolve it through the [common page](#common-feature-report-layout) and
verify Application usage `0x0010` on the [vendor Usage Page](#hid-interface-reference).

1. **Discover:** acquire ownership and read capabilities and the current
   clock and controller state in one INFO Feature report.
2. **Prepare:** [synchronize](#i2c_sync-0x14) if the prior handoff is
   uncertain. Change the clock only if needed.
3. **Transfer:** send one complete operation and wait for its result.

Feature report IDs and command codes are separate namespaces. In this
section `FEATURE:0xNN` denotes a Feature report ID and `COMMAND:0xNN`
denotes a core command. Only commands use
[Output and Input reports](#report-id-allocation) and transaction IDs.

| Access | Request body | Success data |
| --- | --- | --- |
| FEATURE:0x03 INFO | HID GET_REPORT | [Capabilities, clock and controller state](#i²c-info-capabilities) |
| COMMAND:0x03 SET_CONFIG | `clock_khz:u16` | Applied `clock_khz:u16` |
| COMMAND:0x15 I2C_TRANSFER | `target:u16, w:u16, r:u16, tx:bytes[w]` | `rx:bytes[r]` |
| COMMAND:0x14 I2C_SYNC | `token:bytes[8]` | Echo token; [recovery only](#i2c_sync-0x14) |

Command `0x01` is SPI-only (UNSUPPORTED on I²C). Former commands
`0x02` and `0x10..0x13` are unassigned (UNKNOWN_COMMAND). Never guess an older layout.

### I²C INFO capabilities

Read exactly 64 bytes including report ID using HID `GET_REPORT` on the
selected I²C interface (`bmRequestType=0xA1`, `bRequest=0x01`,
`wValue=0x0303`, `wIndex=bInterfaceNumber`, `wLength=64`). No core header,
fragmentation or transaction ID. Reject `SET_REPORT`. Reads MUST NOT touch
the bus, consume a pending response, affect ID history, extend deadlines
or wait for a transaction to complete. A read is not a recovery barrier.

| Offset including ID | Type | Meaning |
| ---: | --- | --- |
| 0 | u8 | Report ID `0x03` |
| 1 | u8 | Logical page, exactly `0x10 + i` |
| 2 | u8 | `features`: bit 0 ten-bit addressing, 1 write-read, 2 address probe, 3 monitored multi-master acquisition; others zero |
| 3 | u8 | `speed_count`: 1..16 |
| 4 | u16 | `buffer_bytes`: read-only payload capacity, at least `max(max_write, max_read)` |
| 6 | u16 | `max_write`: positive write byte limit |
| 8 | u16 | `max_read`: positive read byte limit |
| 10 | u16 | `fragment_ms`: nonzero inter-fragment deadline |
| 12 | u16 | `operation_ms`: nonzero execution budget including cleanup |
| 14 | u16 | `clock_khz`: currently committed nominal clock, one of the supported rates |
| 16 | u16[speed_count] | Supported nominal clocks in whole kHz, strictly increasing, 1..1000 |
| 16 + 2 * speed_count | bytes[32 - 2 * speed_count] | Zero padding through byte 47 |
| 48 | u8 | `controller_state`: 0 operational, 1 inhibited; other values reserved |
| 49 | bytes[15] | Reserved zero |

Use a finite host deadline. Before any channel command validate the
descriptor, length, ID, page, all fields and padding. Fail discovery on
any mismatch or failed read. Seven-bit addressing, write and read are
mandatory. Combined transfers use independent directional limits; neither
their sum nor the storage capacity replaces those limits. `buffer_bytes`
is informational payload capacity, not a transaction limit, allocation
size or a requirement for contiguous RAM. For separate buffers report the
largest usable single-phase capacity. Hosts validate transfers against
`max_write` and `max_read` even if `buffer_bytes` is larger.

`controller_state` is local to this HID interface. It reports neither bus
idle nor target health. At startup and after reset or reconnect, publish 0
only once initialization and the [safe-resume conditions](#i²c-bus-rules)
succeed. A channel that fails initialization MAY still enumerate with state
1 if it can provide valid INFO (including a committed nominal clock) and
enforce inhibition. Do not expose a channel with fabricated discovery data.
Inhibition and recovery on one channel MUST NOT change sibling state.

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
byte 48 and reject nonzero bytes 49..63. In a released major, a later minor
MAY assign bytes 49..63 to optional
information only. Interpret assignments by the version advertised on
the common page. A device sends zero in unassigned bytes. Hosts reject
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
  reset or reconnect. There is **no protocol default**. Hosts MUST verify
  the INFO clock against the rate list and each successful SET_CONFIG echo
  against the request.
* Serialize configuration with transfers under the same exclusive owner.
  SET_CONFIG commits atomically before OK; rejected settings leave the
  previous value unchanged. It generates no bus traffic or flash writes.
  Each transfer uses the committed clock through STOP or abort. Hold the
  channel lock from checking the shared clock through validation of
  the dependent transfer result. All target handles on one interface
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

Send these commands and receive their results on the selected I²C channel
page. Offsets below are relative to the **request body**: they do not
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

**Acquisition policy.** Feature bit 3 advertises reliable third-party
START/STOP tracking and arbitration, not the wiring or number of masters.
The system integrator establishes topology outside OHBP. The timed-only
path requires a documented single-master guarantee enforced by the board
configuration. A capable controller may use that path in such a deployment.
Otherwise use monitored acquisition, including when topology is unknown.
Without bit 3 in that case the host MUST refuse bus access locally and
the adapter MUST reject any attempted acquisition with BUS_BUSY. Neither
an exclusive HID open nor SET_CONFIG establishes physical exclusivity.

**Unknown history.** At startup or after loss of reliable tracking (including
sleep or peripheral disable), discard cached idle. In monitored mode,
require an observed STOP or a documented system reset observed by the
adapter that quiesces **all** bus masters with tracking active before
any can restart. USB reconnect, local controller reset or a long high data
bit alone is not evidence. Until such an event return BUS_BUSY immediately;
a quiet shared bus may require coordinated initialization. In single-master
mode both lines high suffice to begin qualification without a prior STOP.

**Qualification.** For unknown history, require both lines continuously high
for the applicable I²C bus-free time followed by an additional guard of
`max(50, ceil(1000 / min_rate_khz))` microseconds (integer ceiling, slowest
advertised rate). With continuously known history, an ordinary STOP requires
only the bus-free time. Do not reapply these intervals to a repeated START.
A peer START marks the bus busy until STOP. A new STOP during qualification
restarts the full required interval, including at its boundary. Process line
events before timer expiry and recheck immediately before driving START.
Never wait for a peer to finish within a request. Budget the full applicable
intervals before the abort cutoff inside `operation_ms`; if qualification
cannot finish before the cutoff, return BUS_BUSY without START. The adapter
MUST reserve time for worst-case qualification as well as the nominal
maximum transfer when advertising its execution budget.

| Condition | Result |
| --- | --- |
| Another master owns the bus, acquisition guard is interrupted, or SDA or SCL is low when acquiring it | BUS_BUSY; no START |
| Required monitoring or evidence of idle is absent | BUS_BUSY; no START |
| Known STOP, but its bus-free interval has not elapsed | Wait for the remaining interval before START; respect the abort cutoff |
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

SYNC is a mandatory **per-interface ordering barrier**. Use it after an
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

1. **Host:** Quarantine this interface and establish exclusive ownership.
   Stop normal submissions. Cancel and join old host I/O, ensuring no old
   OUT can arrive after SYNC and no prior reader can consume its reply.
   Verify the route, version, report sizes and static capabilities. If ordering or ownership
   cannot be guaranteed, remain quarantined.
2. **Host:** Start draining queued Input reports in order **before** sending
   SYNC. Keep reading concurrently while submitting SYNC with a new ID and
   token, even if OUT is blocked. Use ordinary framing and a finite overall
   deadline covering prior execution, draining and the entire handshake.
   Use a fresh token even across process restarts, not a counter reset on open.
   The host MUST use a cryptographically strong random source or an
   equivalent broker or durable counter scoped to the physical adapter and
   channel. It MUST not reuse a token retained in its current owner state.
   A random source does not need a durable broker or persistent device
   identifier.
   If a pending response cannot be drained, old host I/O cannot be fenced,
   or the OUT path never accepts SYNC before the finite deadline, recovery
   fails locally and the interface remains quarantined. Do not declare the
   channel synchronized or reset the adapter implicitly.
3. **Device:** Finish or safely abort active work within its existing
   budget. Deliver all pending response fragments before accepting SYNC;
   normal OUT backpressure still applies. In Receive only, a valid first
   SYNC fragment (offset zero, valid request header, version, ID, length
   eight and padding) replaces an unfinished assembly on this interface
   without dispatching or replying to that assembly. Apply normal assembly
   and validation to SYNC, including duplicate-ID checks.
4. **Device:** Return OK only after all earlier work is quiescent and no
   old callback or report can follow the echo. If cleanup cannot guarantee
   this, return INTERNAL and inhibit transfers until safe. An already
   inhibited channel rejects SYNC during validation, before the barrier.
   Even a successful barrier does not establish physical bus idle.
5. **Host:** Discard stale reports until a complete, valid OK response
   matches this interface, version, command, ID **and token**. Discard
   stale fragmented echoes as complete messages, never mixing fragments
   across message boundaries. A matching DUPLICATE is not success: stay
   isolated and use a new ID and token for any new attempt. Only after OK
   start a fresh INFO Feature read and require a valid state-0 snapshot before
   resuming transfers. SYNC preserves the committed clock. A read started
   before the echo cannot resolve a lost SET_CONFIG reply. On error,
   missing echo, failed readback (including state 1) or deadline expiry,
   fail locally and keep the channel isolated. A new SYNC attempt uses a
   fresh ID and token; never replay the old transfer automatically.

Apply the [normal ID rules](#ownership-timing-and-recovery) to SYNC,
including rejection for inhibition. An error has no token and cannot
establish a barrier.

**Token allocation:** Treat the eight-byte token as a nonce, scoped by the
physical adapter and channel. Use either a cryptographically strong random
source or an equivalent broker or durable counter; a host that cannot
guarantee token freshness by either method MUST fail closed and keep the
channel quarantined. A random collision is possible in the mathematical
sense but is negligible for 64 random bits compared with the finite number
of stale reports that one channel can retain. The transaction
ID, command and protocol version are also part of response correlation.
Hosts MUST reject a token already retained in the current synchronization
attempt. A broker or durable counter MAY replace randomness where it can
reliably establish a device- and channel-specific namespace, but is not
required. A device ID alone is not such a namespace because IDs can be
absent or duplicated, and an exclusive open alone does not establish token
history.

If the host cannot establish token freshness or cannot establish the required
I/O fencing, it MUST keep the channel quarantined. A coordinated, confirmed
reset or disconnect and fresh enumeration is the existing last resort;
it affects sibling channels and does not resolve prior bus effects.
After such a barrier with no intervening owner, the fresh-reset rule above
applies. Implementations MUST NOT assume that reopening, process exit or
an unverified reset removed old replies.

**Portability limitation (non-normative):** For each OS, backend and adapter,
exclusive ownership, cancellation and joining of old I/O, Input draining
concurrent with blocked Output, and fragmented echo delivery must be
demonstrated. A backend that cannot provide these operations cannot claim
to synchronize an unclean I²C handoff; it MUST remain quarantined. This is
a transport limitation, not permission to weaken token or I/O correlation.

For example, after losing the response to ID 5 on I²C 0, drain that
interface and send SYNC ID 6 with body `01 02 03 04 05 06 07 08`.
An old ID 5 result is not the barrier. After the matching echo, read
Feature `0x03` without consuming ID 7. I²C 1 and SPI continue without rediscovery.

## SPI channel pages

SPI channel `i` uses logical page `0x30 + i`. Open the HID interface
mapped to that page by the common Feature report. Send channel `INFO` (`0x01`) on
that interface to discover supported modes, bit order, speeds, transfer
limit and per-select polarity. The [SPI INFO layout](#command-0x01-info)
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
2. Assuming verified clean ownership, read Feature `0x03` on that interface.
   Confirm write-read support and
   check the current clock. If needed, select an advertised rate with SET_CONFIG.
3. Send `I2C_TRANSFER` (`0x15`) on page `0x10`, specifying address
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

| Logical page | USB interface | Application usage | Discovery | Purpose |
| --- | --- | --- | --- | --- |
| `0x00` | 0 | `0x0001` | Feature `0x01` | Adapter management |
| `0x10` | 2 | `0x0010` | Feature `0x03` | I²C 0 |
| `0x11` | 4 | `0x0010` | Feature `0x03` | I²C 1 |
| `0x30` | 3 | `0x0020` | Command `0x01` | SPI 0 |
| `0x31` | 5 | `0x0020` | Command `0x01` | SPI 1 |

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

On interface 2 read the I²C INFO Feature report:

```text
GET_REPORT Feature 03:
03 10 02 01 20 00 20 00 20 00 f4 01 e8 03 64 00 64 00 + 46 zeros
```

This single-master installation uses an operational channel (byte 48 is
zero) supporting write-read, 32 bytes in each direction and one clock.
Bytes 14–15 give the current 100 kHz setting (`64 00`); bytes
16–17 list that same rate as supported. No configuration command is needed.
Transaction `0x1234` writes one register byte, issues a
repeated START and reads two bytes without releasing the bus.

```text
OUT 01 34 12 00 00 | 4f 48 42 50 00 00 00 15 34 12 07 00 00 00 | 50 00 01 00 02 00 10 + 38 zeros
IN  02 34 12 00 00 | 4f 48 42 50 00 00 01 15 34 12 02 00 00 00 | ab cd + 43 zeros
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
| I²C only | `0x03` | `0x0005` | Feature | Device to host, control GET_REPORT | 64 | I²C capabilities, clock and controller state |

The [common page](#common-page-0x00) defines its Feature report.
All application and report usages are on HID Usage Page `0xFF00`; report ID `0x00` is
unused. Report IDs are scoped by interface and report type. The recommended
channel baseline is 64 bytes including the ID in each direction. Read the
actual sizes from the [report descriptor](#usb-hid-binding).

Every channel command and its response MUST use the same logical page and its mapped
HID interface: the host sends Output report `0x01` there and receives Input
report `0x02` there. All fragments remain on that interface. For example,
I²C read commands and their results for page `0x10` all use page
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
4. Open that interface and establish ownership and report sizes. Read
   [I²C Feature INFO](#i²c-info-capabilities) or send the
   [SPI INFO command](#command-0x01-info). Match the reported page or
   bus type and channel ID to the mapping before bus access.
5. Use the matching handle for every fragment of the transfer and its
   reply. Verify the [I²C clock](#i²c-channel-configuration) or select
   an SPI speed index. Put the I²C target at request body offset 0 or the SPI chip-select
   index at offset 3. Neither is a controller number.

See the [wire examples](#wire-examples) for a concrete
mapping and bus operations.

## Core messages

An OHBP **channel** is one independently addressable controller with its
own discovery data, request state and deadlines. The transport selects the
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
and transaction ID. The interface and ID together identify a transaction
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
such profile exists. Use that selected version in every core request.
Never negotiate on a bus operation. The common and I²C Feature
report layouts and reserved-zero rules remain unchanged within a major
version except for the [I²C extension area](#i²c-info-capabilities).
Incompatible changes require a new major; protocol release patch
numbers do not affect wire behaviour.

### Commands and discovery

SPI INFO is defined below; other command layouts and success responses
are owned by the [I²C](#i²c-master) and [SPI](#spi-master)
pages. See [Results](#results) for errors.

### Command 0x01 INFO

This command is mandatory on SPI pages only and returns the channel type, index,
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
IDs MUST be dense per family as specified by the [common page](#common-feature-report-layout);
they do not equal USB interface numbers by implication. Adapter-wide ID
and firmware version are reported only by the common Feature report.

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
a non-I²C interface carrying that status is an impossible response and MUST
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
2. Immediate duplicate ID, then command assignment, then interface type.
   A known command for a different interface or family returns UNSUPPORTED.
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

The descriptor MUST use the [HID interface assignments](#hid-interface-reference)
and [report IDs and usages](#report-id-allocation) above, with exactly
one top-level Application collection per interface.
Hosts MUST verify that descriptor usage, page mapping and channel INFO agree; descriptor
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
I²C additionally requires the fixed INFO Feature report. It does not
replace either interrupt report. SPI requires no Feature report.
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
85 03 09 05 95 3f b1 02
c0
```

For SPI, replace Application usage `09 10` with `09 20` and omit the
entire Feature item line starting `85 03`. The management report descriptor is:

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
reading it. Before channel discovery, establish the channel usage,
all required report sizes, correct interface routing and ownership. If the backend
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

This state machine applies to channel commands, not Feature reports.

| State | Event | Required action and next state |
| --- | --- | --- |
| Idle | Valid first slice | Start assembly; go directly to Validate if complete, otherwise Receive |
| Receive | Next valid slice | Advance offset; remain in Receive or enter Validate at T |
| Receive | Valid first I²C SYNC slice on I²C, before conflict handling | Replace partial assembly; Validate if complete, otherwise Receive |
| Receive | Conflict, bad padding or gap expiry | Clear assembly; Respond with the framing error for the original identifiable request, otherwise return to Idle |
| Validate | Otherwise valid I²C SYNC while inhibited | Record ID on entry to Respond; return CONTROLLER_INHIBITED without entering the barrier |
| Validate | Other complete message | Apply validation order; Respond on error, INFO, completed I²C configuration or SYNC barrier; enter Execute for transfers |
| Execute | Completion, failure or abort cutoff | Finish or abort, clean up within the execution deadline, then Respond once |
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
  discovery-command collision use a fresh ID on that interface.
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
  accepting new transfers. Start framing idle; never resume an interrupted
  transfer. If I²C cleanup cannot establish the
  [safe-resume conditions](#i²c-bus-rules), keep that channel's transfers
  inhibited even after reset or reconnect.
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
| [Common page](#common-page-0x00) | Management Feature report, identity and page-to-interface mapping |
| [I²C pages](#i²c-channel-pages) | I²C Feature INFO, command layouts, capabilities and bus semantics |
| [SPI pages](#spi-channel-pages) | SPI command layouts, capability bits and bus semantics |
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
