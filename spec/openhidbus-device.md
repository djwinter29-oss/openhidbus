# OHBP device implementation reference

> Historical companion for the pre-v1 design. This document is not a
> requirement source for released OHBP v1; use the v1 protocol and device
> references under `docs/reference/`.

This document is the device-side companion to the
[OpenHIDBus Protocol (OHBP) specification](../docs/reference/openhidbus-protocol.md). It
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
[Reading the contract](../docs/reference/openhidbus-protocol.md). The
rules apply to any adapter, whatever its microcontroller, USB stack or
operating system; no section depends on a particular controller.

## Contents

1. [I²C bus behaviour](#i²c-bus-behaviour)
2. [SPI exchange behaviour](#spi-exchange-behaviour)
3. [Safe resume](#safe-resume)
4. [Channel reset execution](#channel-reset-execution)
5. [Scheduling independent channels](#scheduling-independent-channels)
6. [Diagnostic counters](#diagnostic-counters)
7. [Report transfers](#report-transfers)
8. [Device conformance](#device-conformance)

Informative implementation techniques, such as a shared I²C payload
buffer, are in the [device implementation guide](../docs/device/implementation-guide.md).

## I²C bus behaviour

Apply the committed clock before START. Honour target clock stretching
until the [abort cutoff](../docs/reference/openhidbus-protocol.md) or, if nonzero, until the
[stretch timer](#clock-stretch-timing) expires.

### Acquiring the bus

Every 0.1 channel has `topology` 1 (single master); a shared or unknown
bus is not exposed as a channel. An exclusive HID open and a clock write
do not establish physical bus ownership.

* At startup, after a channel reset or after the controller was disabled,
  require both lines continuously high for the applicable I²C bus-free
  interval and then a guard of `max(50, ceil(1000000 / clock_hz))`
  microseconds, using integer ceiling and the committed `clock_hz`: at
  least 50 µs and one clock period. The guard keeps a line that was just
  released, or that rises slowly through the pull-up, from being taken as
  idle.
* After the adapter's own STOP, wait only for the remainder of the
  bus-free interval. A repeated START does not insert or restart a
  bus-free interval.
* Never wait for another master to finish. If a line is low, the
  required idle evidence is missing, or qualification cannot finish
  before the abort cutoff, return BUS_BUSY without START.
* Process line events before timer expiry and recheck immediately before
  driving START.
* Include worst-case qualification, the maximum transfer and cleanup in
  the advertised `operation_ms` budget.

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
  [abort cutoff](../docs/reference/openhidbus-protocol.md) and report as in [bus errors](#bus-errors).
* **No timer.** A device that cannot time continuous stretch periods
  MUST advertise `stretch_ms` 0; then only the abort cutoff bounds
  stretching.
* **Earlier cutoff.** The [abort cutoff](../docs/reference/openhidbus-protocol.md) always applies and
  can end a stretch period shorter than `stretch_ms` with BUS_TIMEOUT.

### Bus errors

| Condition | Result |
| --- | --- |
| Another master owns the bus, idle evidence is absent, or SDA or SCL is low when sampled for acquisition | BUS_BUSY; no START |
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
  [progress](../docs/reference/openhidbus-protocol.md); never guess. Unsafe cleanup still takes
  precedence.
* Never start the second phase after a failure.
* The master ACKs all but the last received byte and NACKs the last
  normally.
* No intermediate STOP, other command or automatic retry is permitted.
* On failure, attempt STOP if still in control and possible, never after
  arbitration loss.
* Firmware owns controller cleanup. It MUST NOT clock a stuck target
  free automatically: that can disturb target state, and 0.1 defines no
  bus clear.

## SPI exchange behaviour

### Exchange

* Establish inactive select levels before enabling outputs at startup and
  after reset. Keep all selects inactive while configuring mode, order and
  clock, and move SCK to the new CPOL idle level before asserting a
  select, as required by [SPI wire settings](../docs/reference/openhidbus-protocol.md).
* Assert only the requested select once, clock exactly `8*n` cycles full
  duplex in byte order on success, then deassert. With TX clear,
  transmit the request's single fill byte for every clocked byte; with RX clear,
  discard received bytes without storing them. Return one received byte
  per clocked byte only when RX is set; see
  [directions](../docs/reference/openhidbus-protocol.md).
* Gaps between bytes are allowed. There is no guaranteed cadence and no
  select hold across requests.
* On failure or abort, apply the [abort sequence](#spi-abort-sequence)
  before replying.

### SPI abort sequence

At the [abort cutoff](../docs/reference/openhidbus-protocol.md), on a controller failure and in a
[channel reset](../docs/reference/openhidbus-protocol.md), stop an exchange in this order:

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
| The exchange is incomplete at the [abort cutoff](../docs/reference/openhidbus-protocol.md), for example a stalled controller or DMA | BUS_TIMEOUT if cleanup establishes a safe state; otherwise INTERNAL |
| The controller reports a failure, for example an overrun or mode fault | BUS_ERROR if cleanup establishes a safe state; otherwise INTERNAL |

The I²C-only statuses never occur on SPI
([Results](../docs/reference/openhidbus-protocol.md)): the adapter is the only
master and SPI has no acknowledgement. A target
that does not drive valid data causes no detectable error; see
[recovery limits](openhidbus-host.md#recovery-limits).

### SPI timing

Boards MUST document select setup, hold and minimum inactive
timing, clock tolerance and any inter-byte gap guarantees. The wire
profile provides no programmable delays or select hold across requests;
see [SPI payload sizing](../docs/reference/openhidbus-protocol.md).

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
described in [controller state](../docs/reference/openhidbus-protocol.md).

## Channel reset execution

[Channel reset](../docs/reference/openhidbus-protocol.md) defines what a reset guarantees and when
its epoch is published. This section explains how a device meets that
contract.

**Bus work only.** After acceptance, a reset aborts and reinitializes
the controller, bounded as in
[reset timing](../docs/reference/openhidbus-protocol.md): `operation_ms` from
the accepted reset write that started it; a joining reset never
extends it. It never waits for USB. Publish the new `reset_epoch`
as soon as that work finishes, in one atomic update with the resulting
`controller_state`. At `0xffffffff`, stall a further reset before changing
channel state: this value never wraps and requires a new USB session or
adapter power cycle.

**Old Input reports.** Withdraw this channel's not-yet-started Input
reports where the USB stack allows it, and arm no new one for work accepted
before the reset. A report already started finishes without interleaving;
a report that cannot be withdrawn may be delivered and discarded by the
host using its old `epoch`. Its completion MUST NOT release a later
generation's response state. Never delay epoch publication or sibling bus
execution to wait for it.

**Expected trace.** Channel A has an old response armed on the IN
endpoint when the host stops reading Input reports; the host then resets
A while sibling B executes a transfer. The host
[reset procedure](openhidbus-host.md#channel-reset-procedure) forbids
this pause; the trace shows that the device stays correct even so:

| Time | Channel A | Channel B |
| --- | --- | --- |
| Reset accepted | State 2 published; Output reports discarded | Unaffected; continues executing |
| Within `operation_ms` | Abort and reinitialization finish; epoch and state published atomically | Bus work finishes and the result is ready within its own `operation_ms` |
| Host resumes reading Input reports | Old report delivered and discarded by the host as stale | Result delivered without starvation |

## Scheduling independent channels

[Independent channels](../docs/reference/openhidbus-protocol.md)
states what the device guarantees; this section adds how to schedule it.

* Run each channel's bus work, deadlines and cleanup independently of
  every other channel's USB delivery, reset or inhibition. A held Input
  report or reset on one channel MUST NOT delay another
  channel's bus execution or result-ready time.
* The interrupt IN endpoint is shared, so delivery of a ready result
  depends on host polling. Arbitrate ready Input reports fairly: once a
  channel is ready, no other channel is selected more than once before
  it. An already-started report completes before another selection.
* Sharing CPU, memory or DMA between channels is permitted if scheduling
  meets every advertised deadline under concurrent load.
* **Delivery before the next request.** Recognise delivery of a
  channel's response before handling an Output report that the USB host
  sent after receiving it. Where the USB stack can report a new OUT
  transfer before the completion of an earlier IN transfer, first
  process any IN completion the controller has already recorded, for
  example by checking the IN endpoint status, as
  [request acceptance](../docs/reference/openhidbus-protocol.md)
  requires. Discard the report as arriving during Respond only if the
  response is still undelivered.
* The [abort cutoff](../docs/reference/openhidbus-protocol.md) is not a wire
  field. Fixtures MUST exercise the `operation_ms` boundary rather than
  assume a universal percentage or fixed reserve.

## Diagnostic counters

[Channel diagnostics](../docs/reference/openhidbus-protocol.md)
defines what each counter means; this section adds how to keep them.

* Keep the counters in RAM per channel and never write them to flash.
  Update them outside timing-critical bus paths, for example when the
  dispatcher classifies a report and when it prepares a result; counting
  MUST NOT delay bus execution or result-ready time.
* Feature reads may run in a USB interrupt while a channel updates its
  counters from another context or core. Make each INFO snapshot
  untorn, for example by updating and copying under the same short
  critical section or sequence lock that protects `controller_state` and
  `reset_epoch`, so that no counter is read half-updated and the counters, state and
  epoch come from one instant.
* `transactions` and `faults` are
  [best-effort](../docs/reference/openhidbus-protocol.md): skip an
  update rather than take a lock, wait or extend cleanup for it.

## Report transfers

[Report framing](../docs/reference/openhidbus-protocol.md) defines how a
transfer ends and which transfers are discarded. To implement it:

* Keep one Output assembly for the interface: the report ID, a byte count,
  a flag for a nonzero byte beyond `R_i`, and a flag for a reset. Store
  only the first `R_i` bytes.
* Finish the assembly on a packet shorter than 64 bytes, or on every
  nonempty packet if no report exceeds 64 bytes. The USB stack must
  therefore expose the length of the last packet of each OUT transfer.
* When a channel reset is accepted, and again when it completes, set the
  reset flag if the unfinished assembly carries that channel's report ID.
* Never finish or drop an assembly on a timer or on suspend. Drop it on
  `CLEAR_FEATURE(ENDPOINT_HALT)` for OUT and at every USB session end.

## Device conformance

Device vectors use the naming rule in
[OHBP conformance](openhidbus-conformance.md). Wire behaviour is tested
with fakes; electrical rules additionally need captured pin traces, which
are separate evidence and never substitute for vectors.

| Prefix | Rule source | Minimum coverage |
| --- | --- | --- |
| `DEV-I2C-ACQ` | [Acquiring the bus](#acquiring-the-bus) | Guard interval, a low line and an interrupted qualification each return BUS_BUSY with no START |
| `DEV-I2C-STR` | [Clock-stretch timing](#clock-stretch-timing) | Stretch of exactly `stretch_ms` completes; stretch beyond `stretch_ms + 1 + stretch_ms / 8` returns BUS_TIMEOUT; adapter-driven low time not counted; abort cutoff before expiry, including a stretch shorter than `stretch_ms` ended by the cutoff with BUS_TIMEOUT |
| `DEV-I2C-ERR` | [Bus errors](#bus-errors) | Each row with its status, progress counts and STOP behaviour |
| `DEV-SPI-MODE` | [Exchange](#exchange) | Pin traces for consecutive exchanges switching CPOL 0→1 and 1→0: every select inactive while settings change, SCK at the new idle level before select assertion, and exactly `8*n` clock cycles |
| `DEV-SPI-ABT` | [SPI abort sequence](#spi-abort-sequence) | Every trace row for CPOL 0 and 1, at the abort cutoff and in a reset |
| `DEV-RST` | [Channel reset execution](#channel-reset-execution) | Expected trace: bus work and epoch publication within `operation_ms` while an old report is still armed; one epoch increment; a joining reset neither restarting nor extending cleanup; repeated reset writes do not delay bus work; pre-reset packets already in the OUT FIFO are drained and marked before epoch/state 0 publication, and packet arrivals during reset are discarded |
| `DEV-SCHED` | [Scheduling independent channels](#scheduling-independent-channels) | Sibling execution and result-ready times unaffected by a held report, reset or inhibition; no starvation once polling resumes; a request sent right after its predecessor's IN completion is never discarded, including when the OUT completion is reported first |
| `DEV-SUSP` | [USB reset and disconnect](../docs/reference/openhidbus-protocol.md) | Suspend during execution on a device that cannot sustain it: STOP or select deassertion before power is reduced, and the held result delivered after resume; state lost in suspend always followed by a new USB session |
| `DEV-DIAG` | [Diagnostic counters](#diagnostic-counters) | No torn or mutually inconsistent counters in INFO read concurrently with maximum-rate transfers on every channel; result-ready times unchanged with counting active; reset and fault cleanup times unchanged by counting |
