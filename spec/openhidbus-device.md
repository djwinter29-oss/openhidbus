# OHBP device implementation reference

This document is the device-side companion to the
[OpenHIDBus Protocol (OHBP) specification](openhidbus-protocol.md). It
specifies how an adapter drives the I²C and SPI wires, cleans up after an
abort or reset and schedules independent channels. Most of its rules are
visible only on the bus, not in reports, so conformance needs electrical
traces as well as wire vectors. The protocol specification remains the
authority for every wire layout, numeric assignment, status meaning and
report-visible state transition; if this document appears to conflict
with it, the protocol specification wins and the conflict is a defect to
report. Host obligations are in the
[host implementation reference](openhidbus-host.md).

Requirement levels and encoding follow
[Reading the contract](openhidbus-protocol.md#reading-the-contract). The
rules apply to any adapter, whatever its microcontroller, USB stack or
operating system; no section depends on a particular controller.

## Contents

1. [I²C bus behaviour](#i²c-bus-behaviour)
2. [SPI exchange behaviour](#spi-exchange-behaviour)
3. [Safe resume](#safe-resume)
4. [Channel reset execution](#channel-reset-execution)
5. [Scheduling independent channels](#scheduling-independent-channels)
6. [Shared I²C payload buffer (non-normative)](#shared-i²c-payload-buffer-non-normative)
7. [Device conformance](#device-conformance)

## I²C bus behaviour

Apply the committed clock before START. Honour target clock stretching
until the [abort cutoff](openhidbus-protocol.md#deadlines) or, if nonzero, until the
[stretch timer](#clock-stretch-timing) expires.

### Acquiring the bus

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

### Monitored multi-master acquisition (optional)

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

### Clock-stretch timing

This section defines the stretch timer behind INFO `stretch_ms`.

* **Start.** A stretch period starts when the adapter releases SCL and
  SCL stays low, so that the low level is held by another device rather
  than by the adapter. Time the adapter itself drives SCL low is never
  stretching.
* **End.** The period ends when SCL is observed high.
* **Expiry.** With a nonzero `stretch_ms`, the stretch timer MUST NOT
  expire for a period of at most `stretch_ms` milliseconds and MUST
  expire for a period longer than `stretch_ms + 1 + stretch_ms / 8`
  milliseconds (integer division), for example 29 ms when `stretch_ms`
  is 25. A period between those bounds MAY expire the timer. The
  tolerance absorbs timer granularity and clock tolerance; it is not
  extra stretching that targets may rely on.
* **Action.** On expiry, abort the transfer as for the
  [abort cutoff](openhidbus-protocol.md#deadlines) and report as in [bus errors](#bus-errors).
* **No timer.** A device that cannot time continuous stretch periods
  MUST advertise `stretch_ms` 0; then only the abort cutoff bounds
  stretching.
* **Earlier cutoff.** The [abort cutoff](openhidbus-protocol.md#deadlines) always applies and
  can end a stretch period shorter than `stretch_ms` with BUS_TIMEOUT.

### Bus errors

| Condition | Result |
| --- | --- |
| Another master owns the bus, required monitoring or idle evidence is absent, or SDA or SCL is low when sampled for acquisition | BUS_BUSY; no START |
| The [stretch timer](#clock-stretch-timing) expires | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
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
  [progress](openhidbus-protocol.md#progress-counts); never guess. Unsafe cleanup still takes
  precedence.
* Never start the second phase after a failure.
* The master ACKs all but the last received byte and NACKs the last
  normally.
* No intermediate STOP, other command or automatic retry is permitted.
* On failure, attempt STOP if still in control and possible, never after
  arbitration loss.
* Firmware owns controller cleanup. Clocking a stuck target free happens
  only through an explicitly requested [bus clear](#bus-clearing).

### Bus clearing

A target left mid-byte by an abort can hold SDA low indefinitely; every
later transfer then returns BUS_BUSY. A channel reset alone does not clear
this. Clocking the target free is an electrical recovery, not command
completion, and can disturb another master or a target's state. A device
MUST NOT clear the bus automatically.

**Bus clear (optional).** Feature bit 4 advertises the bus clear, which a
host requests with a [channel reset](openhidbus-protocol.md#channel-reset) carrying `reset`
2. Bit 4 also requires readable line levels, so a channel advertising it
MUST send `line_state` bit 7 set. Electrical recovery runs in the bus
clear step of the reset, after the abort and before the controller is
reinitialized.

**Quiescence gate.** Before any recovery edge, including the first
pulse and STOP preparation, the device MUST have established all of:

* the aborted operation, its controller and its DMA can no longer drive
  SDA or SCL, and no late completion can re-enable them;
* the device has exclusive control of both pins, for example by
  disconnecting the controller from them;
* every adapter drive on SDA and SCL is released.

If any condition cannot be established, skip electrical recovery
entirely: emit no pulse and no STOP, and continue with controller
reinitialization. If reinitialization then cannot establish the
[safe-resume conditions](#safe-resume), the reset
completes with the channel inhibited.

Once the gate holds:

1. Sample SDA and SCL.
   * If **SCL is low**, do **not** clock and do **not** attempt STOP; exit
     electrical recovery immediately and proceed to controller
     reinitialization.
   * If **both SDA and SCL are high**, the bus is already free; emit no
     recovery pulses and no STOP, and proceed to controller
     reinitialization.
2. Otherwise (**SCL is high and SDA is low**), drive up to nine SCL
   recovery pulses at no more than the committed clock, leaving SDA
   released (high-impedance/open-drain) throughout:
   * Before each rising edge, release SCL and verify that SCL actually
     rises to high within the remaining deadline. If SCL stays low, exit
     electrical recovery immediately without attempting STOP.
   * After each pulse completes, sample SDA. Stop pulsing as soon as SDA
     is observed high. Note that releasing SDA does not guarantee a NACK;
     it only avoids driving the line against a target.
3. If SDA and SCL are both high after step 2, generate STOP using only
   open-drain drive: pull SCL low and verify it is low before pulling SDA
   low. After the required SCL low time, release SCL and verify it rises.
   Hold SDA low while SCL stays high for the applicable STOP setup time,
   then release SDA and verify that it rises with SCL still high. The
   adapter MUST NOT drive a falling SDA edge while SCL is high. If the
   required levels or timing cannot be established within the deadline,
   abandon STOP rather than attempting another pulse.
4. Leave both drives released on every exit. Reserve time for the
   applicable I²C timing, line release and controller reinitialization
   within the reset deadline.

Expected electrical traces of a `reset` 2:

| Observed condition | Recovery edges | Reset outcome |
| --- | --- | --- |
| Abort cannot prove the quiescence gate | None: no pulse, no STOP | Epoch increments once; state 1 if reinitialization cannot establish safe resume, otherwise 0 |
| Initially both lines high or SCL held low | No recovery pulse or STOP | Epoch increments once; state from reinitialization |
| SCL fails to rise during a pulse | Release both drives; no STOP | As above |
| SDA releases on pulse 1 or 9 | End pulsing after that pulse; drive SDA low only with SCL low, then release SCL before releasing SDA | As above |
| SDA remains low after pulse 9 | No STOP; leave both drives released | As above |
| SCL fails to rise during STOP preparation | Release both drives; no further clocking and no confirmed STOP | As above |

In every row, sibling channels see no effect, and INFO reports no clear
outcome; see [reporting the outcome](openhidbus-host.md#requesting-an-i²c-bus-clear).

A completed controller reset is not a cleared bus. The `reset_epoch`
increment with `controller_state` 0 shows only that the controller itself
reset safely; `line_state` is sampled when INFO is read and is not a
record of the clear. A skipped or failed clear can therefore leave
`controller_state` 0 while the physical bus remains unavailable and
transfers return BUS_BUSY. The transfer
[execution budget](openhidbus-protocol.md#execution-budget) alone does not guarantee that
electrical recovery can finish before the reset deadline.

## SPI exchange behaviour

### Exchange

* Establish inactive select levels before enabling outputs at startup and
  after reset. Keep all selects inactive while configuring mode, order and
  clock.
* Assert only the requested select once, clock exactly `8*n` cycles full
  duplex in byte order on success, then deassert. Return one byte per
  transmitted byte.
* Gaps between bytes are allowed. There is no guaranteed cadence and no
  select hold across requests.
* On failure or abort, apply the [abort sequence](#spi-abort-sequence)
  before replying.

### SPI abort sequence

At the [abort cutoff](openhidbus-protocol.md#deadlines), on a controller failure and in a
[channel reset](openhidbus-protocol.md#channel-reset), stop an exchange in this order:

1. Suppress further controller-generated SCK edges and data shifts, for
   example by halting the controller and its DMA.
2. Deassert the selected chip select.
3. If SCK is not at the idle level of the configured CPOL, force it to
   that level. The select is already inactive, so this transition is not
   a clock edge for the target.

The device MUST NOT generate an SCK edge while a select is active after
step 1 begins. If the device cannot establish this sequence, return
INTERNAL and inhibit the channel.

| SCK at abort (CPOL) | Expected pin trace |
| --- | --- |
| At idle (0 or 1) | No further SCK edge; CS deasserts |
| High with CPOL 0 | No SCK edge while CS is active; CS deasserts; then SCK falls to low |
| Low with CPOL 1 | No SCK edge while CS is active; CS deasserts; then SCK rises to high |
| Halt cannot be confirmed | No edge after the failure is detected; INTERNAL and `controller_state` 1 |

### SPI errors

| Condition | Result |
| --- | --- |
| The exchange is incomplete at the [abort cutoff](openhidbus-protocol.md#deadlines), for example a stalled controller or DMA | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| The controller reports a failure, for example an overrun or mode fault | BUS_ERROR if cleanup establishes a safe state; otherwise INTERNAL |

The I²C-only statuses never occur on SPI
([Results](openhidbus-protocol.md#results)): the adapter is the only
master and SPI has no acknowledgement. A target
that does not drive valid data causes no detectable error; see
[recovery limits](openhidbus-host.md#recovery-limits).

### SPI timing

Boards MUST document select setup, hold and minimum inactive
timing, clock tolerance and any inter-byte gap guarantees. The wire
profile provides no programmable delays or select hold across requests;
see [SPI payload sizing](openhidbus-protocol.md#spi-payload-sizing).

## Safe resume

At initialization and after an abort, a controller of either family is
safe to resume only when:

* any old operation cannot generate further bus activity: I²C clocks or
  SPI clocks and select edges;
* its DMA and other hardware work have stopped;
* late completions cannot modify the channel or produce an old response;
* for I²C, the controller has released its SDA and SCL drives. This does
  not require another master or a stuck target to release the physical
  lines;
* for SPI, every select is inactive and SCK is at the idle level last
  configured.

If these conditions cannot be established, the channel is inhibited as
described in [controller state](openhidbus-protocol.md#controller-state).

## Channel reset execution

[Channel reset](openhidbus-protocol.md#channel-reset) defines what a reset guarantees and when
its epoch is published. This section explains how a device meets that
contract.

**Two independent tracks.** After acceptance, a reset makes progress on
two tracks:

* the **bus track**: abort, any permitted bus clear and controller
  reinitialization. It is bounded by `operation_ms` from the latest
  accepted reset write and never waits for USB;
* the **report track**: withdrawal of old Input reports and, where an
  old report is already irrevocably armed on the IN endpoint, waiting for
  the host to collect it. Its duration depends on host polling.

Run the bus track immediately, even while an old Input report is held.
Publish the new `reset_epoch` only when both tracks have finished, in one
atomic update with the resulting `controller_state`.

**Avoiding irrevocable reports.** Prefer USB stacks and buffering that
let an armed Input report be withdrawn. Where withdrawal is impossible,
keep at most one Input report armed on the IN endpoint at a time, so a
reset waits for at most one old report.

**Expected trace.** Channel A has an old response irrevocably armed when
the host stops polling IN; the host then resets A while sibling B
executes a transfer:

| Time | Channel A | Channel B |
| --- | --- | --- |
| Reset accepted | State 2 published; Output reports discarded | Unaffected; continues executing |
| Within `operation_ms` | Abort and reinitialization finish; epoch not yet published | Bus work finishes and the result is ready within its own `operation_ms` |
| Host still not polling | Old report still held; state 2, old epoch | Result waits behind A's armed report |
| Host resumes polling | Old report delivered and discarded by the host; then epoch and state published atomically | Result delivered without starvation |

## Scheduling independent channels

[Independent channels](openhidbus-protocol.md#independent-channels)
states what the device guarantees; this section adds how to schedule it.

* Run each channel's bus work, deadlines and cleanup independently of
  every other channel's USB delivery, reset or inhibition. A held Input
  report, reset or bus clear on one channel MUST NOT delay another
  channel's bus execution or result-ready time.
* The interrupt IN endpoint is shared, so delivery of a ready result
  depends on host polling. Arbitrate ready Input reports fairly, for
  example round-robin by channel, so that once polling resumes every
  ready report is transmitted after a bounded number of other reports.

## Shared I²C payload buffer (non-normative)

Each independent channel can reuse one `max(max_write, max_read)` byte
buffer for both phases (54 bytes at the baseline report size). Keep the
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

## Device conformance

Device vectors use the naming rule in
[Conformance coverage](openhidbus-protocol.md#conformance-coverage). Wire behaviour is tested
with fakes; electrical rules additionally need captured pin traces, which
are separate evidence and never substitute for vectors.

| Prefix | Rule source | Minimum coverage |
| --- | --- | --- |
| `DEV-I2C-ACQ` | [Acquiring the bus](#acquiring-the-bus), [monitored acquisition](#monitored-multi-master-acquisition-optional) | Guard interval, a low line, peer START and an interrupted qualification each return BUS_BUSY with no START |
| `DEV-I2C-STR` | [Clock-stretch timing](#clock-stretch-timing) | Stretch of exactly `stretch_ms` completes; stretch beyond `stretch_ms + 1 + stretch_ms / 8` returns BUS_TIMEOUT; adapter-driven low time not counted; abort cutoff before expiry |
| `DEV-I2C-ERR` | [Bus errors](#bus-errors) | Each row with its status, progress counts and STOP behaviour |
| `DEV-I2C-CLR` | [Bus clearing](#bus-clearing) | Every expected trace row, with edges, epoch increment, resulting state and no sibling effect; no falling SDA edge while SCL is high |
| `DEV-SPI-ABT` | [SPI abort sequence](#spi-abort-sequence) | Every trace row for CPOL 0 and 1, at the abort cutoff and in a reset |
| `DEV-RST` | [Channel reset execution](#channel-reset-execution) | Expected trace: bus track within `operation_ms` while an old report is held; one epoch increment published after retirement; joined resets; no clear restarted |
| `DEV-SCHED` | [Scheduling independent channels](#scheduling-independent-channels) | Sibling execution and result-ready times unaffected by a held report, reset or inhibition; no starvation once polling resumes |
