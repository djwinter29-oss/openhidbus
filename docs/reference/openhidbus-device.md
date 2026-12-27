# OpenHIDBus device implementation reference

This guide describes one way to implement OHBP adapter firmware. The
[protocol reference](openhidbus-protocol.md) defines the requirements for
interoperability.

Numbers marked *unmeasured* are starting points, not test results.

## Contents

- [USB handling](#usb-handling)
- [Running a request](#running-a-request)
- [I²C acquisition and stretching](#i²c-acquisition-and-stretching)
- [SPI configuration and exchanges](#spi-configuration-and-exchanges)
- [Shared hardware](#shared-hardware)
- [Stopping safely](#stopping-safely)
- [Sessions](#sessions)
- [Reboot and watchdog](#reboot-and-watchdog)
- [Suspend](#suspend)
- [Board documentation](#board-documentation)

## USB handling

**Feature reports.** Separate control requests from bus work, so held buses and
long transfers cannot block them. Aim for 50 ms (*unmeasured*). Copy or swap a
complete immutable INFO snapshot; never mix old/new fields.

USB callbacks must not wait for tasks, interrupts, channel/controller locks,
DMA, resources, cleanup or deadlines. A bounded non-waiting critical section
may copy a snapshot or mark queued state; otherwise copy/enqueue bounded work
independent of bus progress.

For System Reset, stall invalid actions, reserved bytes, wrong lengths and
writes after acceptance. A valid data stage marks reboot pending and returns.
Only status-stage completion accepts it and starts teardown/reboot. Clear pending
reboot if that stage fails to complete, including on new SETUP or USB reset.

**Receiving.** Process Output reports in the order in which USB delivers them.
Before advertising INFO, reserve an assembly buffer large enough for the
channel's full `max_message_size`, including the largest partial request that
must survive suspend. Do not advertise limits that the firmware cannot retain.

**End of a response.** After validating the complete response, the host may
send again before firmware handles transmit completion. At final IN-frame
commit, update [duplicate history](openhidbus-protocol.md#sequence-numbers)
before clearing busy, and retain that frame while accepting the next request.

**Sending.** Queue at most one frame per channel at a time and serve ready
channels in turn. The protocol leaves the algorithm to you but
[limits the wait](openhidbus-protocol.md#interface-and-endpoints): once a channel
has a frame ready, each other channel may send at most one frame ahead of it.
Fixed channel priorities can break that limit. If a response cannot be delivered
in full, follow the last paragraph of
[Transport failures](openhidbus-protocol.md#transport-failures).

Keep response storage immutable while the channel is delivering it. For every
active channel, retain either the complete response or enough immutable source
data to produce every remaining frame until the final frame is committed.
Do not reuse that storage while a frame is queued, and invalidate it on
session end or channel transport failure before reuse.

**Unused bytes.** Clear the whole report buffer before filling it.

**Channel numbers.** Keep them the same between sessions unless the board's
configuration changes.

## Running a request

For the optional [count-prefixed read](openhidbus-protocol.md#count-prefixed-read),
decode the request sentinel before calculating its length or checking numeric
limits. Reserve storage from INFO limits, not `0xffff`. The controller must
obtain Count and choose its ACK/NACK and data termination within the same
transaction. If the controller cannot NACK an invalid Count without clocking
data bytes, do not advertise this feature. Keep reliable Count and partial
data in the response; include Count in the received-byte counter.

The [read-direction probe](openhidbus-protocol.md#read-direction-address-probe)
has no payload or data clocks. Its request write sentinel is not a numeric
write length, and its response counts are zero. These are specification
requirements, not claims that reference firmware implements either operation.

`operation_ms` covers validation, waiting, execution, cleanup and preparing the
response when one is required and the session continues. Stop bus work early
enough to leave time for cleanup and the response.
Choose limits so that the largest transfer at the slowest clock fits with room
for setup and scheduling before the cutoff, and for cleanup and response
preparation afterward. The timing checks in the protocol cover only the nominal
clocking time.

Publish a command's result in this order:

1. finish cleanup or establish the required failure state;
2. assemble the complete response privately;
3. mark the response prepared and publish the final state and counter changes
   together as one atomic commit;
4. make its frames available to the IN path; and
5. clear the channel busy state when the final frame is committed.

Private assembly is not preparation; the atomic commit is, including a fault
response's `counter_faults` increment. It must fit `operation_ms`. Overlapping
INFO reads see the before/after snapshot; later reads see committed increments
subject to subsequent events. Keep the response immutable until final frame
commit; USB commitment/delivery can still fail after preparation.

INFO can include later events during delivery, not just the pending command.
Unsafe shared hardware publishes state 1 immediately; an older response cannot
restore state 0. Preserve discard and other independent updates when committing
command state/counters. Record confirmed events as they occur, once under
wrapping rules; request-local records are not publication and must not be applied twice.
Coherent snapshots must not delay safety updates to preserve an older generation.

Publish `counter_controls` when control execution begins, and
`counter_transactions` at the bus family's defined execution event. Do not
defer these increments to response preparation or count them again there.

Hold a transfer's byte counts in request-local state until the response is
final. In the commit that marks it prepared, add `write_count` to
`counter_tx_bytes`, unless it is `0xffff`, and add `read_count` to
`counter_rx_bytes`. If no response is prepared, add neither. Publishing bytes as
they go would leave a total that cannot be taken back. See the
[I²C counter rules](openhidbus-protocol.md#i²c-counter-rules) and
[SPI counter rules](openhidbus-protocol.md#spi-counter-rules).

Response-time byte/fault publication must fit the preparation budget;
increase `operation_ms` or reduce pre-commit work otherwise. Execution-event
and discard counters retain their own publication events.

For reset, publish state 2 at execution entry, never on rejection. Unsafe shared
hardware overrides it with state 1 on every dependent channel. Continued
recovery must re-establish safety and restore committed clock/SPI settings
after that event, not session defaults. Failure gives `BUS_ERROR` if reset
gives up early, `BUS_TIMEOUT` on cutoff/suspend abort, or `INTERNAL` if unsafe.
Publish final state before making the response available. A later unsafe event
keeps affected channels in state 1; send prepared `OK` unchanged, as it reports
reset completion, not safety at delivery. See
[Shared hardware](openhidbus-protocol.md#shared-hardware) and
[LC-083 to LC-086 and LC-100](openhidbus-conformance.md#request-lifecycle).

## I²C acquisition and stretching

Before the initial START, use the controller's line-state checks to wait for
a free bus. Leave the stretch timer off. At the cutoff, return `BUS_BUSY`
without generating START if cleanup is safe, or `INTERNAL` otherwise. Do not
try to free a stuck bus by clocking it; that can alter target state.

This wait is part of [execution](openhidbus-protocol.md#requests-and-responses).
If USB suspends during it, either keep waiting or stop and return `BUS_BUSY`
once cleanup is safe. Continuing across suspend gives the request no extra
time. If acquisition reaches the internal cutoff, stop it and return
`BUS_BUSY`; the response must still be ready within `operation_ms`.

Reset the stretch timer each time SCL goes high. Keep the operation deadline
running across stretches so the cutoff can still end the transfer. See
[I²C INFO](openhidbus-protocol.md#i²c-info) for the measurement and tolerance rules.

## SPI configuration and exchanges

Validate [`SET_CONFIG`](openhidbus-protocol.md#spi-configuration)'s full
15-byte request, polarity/reserved bits, delays and timing before any change.
Capabilities are independent: unsupported polarity accepts its fixed INFO
mask, unsupported settings/delays only zero, and word-delay `0xff` only INFO.
Every SPI channel assigns the command and reserves at least 15 message bytes,
even without optional features.

Retain previous settings while applying configuration. Commit all fields only
on success, coherently before `OK`; failures retain them and require restoration
before later bus work, or `INTERNAL` if safety cannot be established. Atomic
publication does not promise simultaneous pin changes. Count one control per
executed command, not field. Configuration preserves state 3's clock requirement;
clock/reset preserve settings. New USB sessions restore board polarity and
session defaults.

Apply polarity with selects inactive and without SPI clocks. Automatic-select
disable keeps every adapter-controlled select driven inactive, not tristated.
For three-wire operation, use the board-defined shared pin. Release it before
read clocks and on completion or failure. Do not generate extra turnaround
clocks or transmit `fill` during a three-wire read.

Budget post-transfer and inter-word waits, direction switching, setup and
cleanup within the existing cutoff and deadline. Word delay includes the
half-duplex write-to-read boundary but excludes the final byte; post-transfer
delay follows the final byte even when automatic select is disabled. On abort,
skip remaining requested waits and follow the
[SPI cleanup order](openhidbus-protocol.md#spi-errors).

## Shared hardware

This setup sequence applies to I²C transfers and SPI exchanges on a ready
channel. Clock, reset and `SET_CONFIG` follow their own
[state transitions](openhidbus-protocol.md#channel-states).

After acquiring a shared controller:

1. check again that the channel is not inhibited;
2. set the channel's committed clock, pin routing, committed SPI settings where
   applicable, and request settings, and confirm them; and
3. only then start I²C bus acquisition or the SPI exchange.

If setup fails, nothing has happened on the bus. If cleanup cannot establish
the safe state, return `INTERNAL` regardless of the first failure. Otherwise
use the first failure to select the status. For example, if the cutoff stops
setup and routing remains unconfirmed, return `BUS_TIMEOUT`. If routing
verification failed first, return `BUS_ERROR` even if cleanup reaches the cutoff.

| Result of setup | Status | State |
| --- | --- | ---: |
| Cutoff or suspend abort stopped setup first | `BUS_TIMEOUT` | 0 if the committed clock and routing are verified; otherwise 1 |
| Configuration failed first | `BUS_ERROR` | 0 if the committed clock and routing are verified; otherwise 1 |
| Controller cannot be made safe | `INTERNAL` | 1 |

Counts are zero in every case. This implementation strategy inhibits the
channel whenever the committed clock or routing cannot be confirmed, even
where the protocol would permit state 0 after
safe cleanup. If the shared hardware itself becomes unsafe, inhibit every
channel that depends on it, not only the channel whose setup failed. Waiting
requests on those channels receive `CONTROLLER_INHIBITED`. If an implementation
chooses state 0 after safe cleanup, it must still establish and confirm the
committed clock and correct routing before later bus work.
For SPI, also confirm its committed settings before later exchanges. Switching
shared hardware must not replace another channel's committed settings.

## Stopping safely

To establish the protocol's [safe state](openhidbus-protocol.md#status-values)
after an abort or reset, check that:

- the controller and its DMA are idle, and no late completion can still arrive;
- for I²C, SDA and SCL are released; and
- for SPI, the clock has stopped, every adapter-controlled select is inactive,
  and the shared data line is released in three-wire mode. An externally
  controlled select is outside the adapter's guarantee.

Releasing the lines is not enough if the controller can still finish an earlier
operation. Tag work with a session or request number so that a late interrupt
cannot affect a newer request.

For SPI, stop both controller and DMA clock generation. Check that disabling
the controller won't force SCK back to idle while the peripheral is still
selected. Follow the [abort sequence](openhidbus-protocol.md#spi-errors). If the
adapter cannot establish the safe state required by the protocol, report
`INTERNAL` and inhibit the affected channel.

## Sessions

**`session_id`.** One simple method is a counter in reset-surviving memory:

- increase it once each time a session starts, skipping zero;
- write it atomically, and protect it with a check value;
- publish the same unsigned 16-bit value in Device Identity and every channel's
  INFO before accepting requests; and
- after power loss, start from any nonzero value.

Increment at session start, not reboot request, to cover USB, reboot and
watchdog paths. Verify retention across every powered reset cause, including
MCU/watchdog resets; ordinary RAM is insufficient if any path erases it.
Counting up is safer than toggling two values because one USB reset may be
followed by multiple sessions. Wrap 65535 to 1. Channel reset leaves source and
copies unchanged and increments controls at execution entry, not a separate
session or successful-reset counter.

**Ending a session.** Stop active work and fence USB endpoints/DMA: cancel or
invalidate pending OUT/IN, clear buffers/history, and prevent stale callbacks
from clearing or publishing new state. Tag queued work/callbacks by generation
or otherwise prove they cannot affect newer work. Restore channel startup
state and SPI defaults, publish matching Identity/INFO IDs, and accept Output
only after old endpoint/callback paths are fenced.

## Reboot and watchdog

- Start the reboot from the status-stage-complete callback, not when the data
  arrives. Otherwise the host may see its write fail.
- Give bus cleanup, endpoint/DMA fencing and reset preparation separate finite
  bounds. When a cleanup bound expires, continue teardown and reboot; a stuck
  bus must not extend or prevent the accepted reboot.
- Measure the detach interval on the target board, and verify USB-stack removal
  before re-enumeration on the hosts and hubs being supported.
- Hung firmware cannot act on a reset or reboot request, so use a hardware
  watchdog. Its restart should detach and reattach like a requested reboot.

## Suspend

Preserve a complete but unstarted request, its partial validation state, channel
busy state and remaining deadline across suspend. Resume validation or
processing after USB resumes; do not report `BUS_TIMEOUT` merely because
execution has not begun.

Finish active work only if the USB suspend power budget allows it. Otherwise
abort it and clean up before reducing power. Keep a prepared response in memory
that stays powered. Preserve partial Output assembly only while the session
remains active and its channel state is valid.

If any required request, response, channel state, partial assembly or callback
generation is lost, detach and reattach rather than continuing from an
incomplete session snapshot.

## Board documentation

State the following for each board:

- clock tolerance, and pin levels while unpowered and during reset;
- SPI select setup and hold times, and gaps between bytes;
- default SPI select polarity, the three-wire shared pin, supported
  configuration features and measured delay behavior;
- which channels share hardware;
- the measured reboot detach interval and the host OS, controller and hubs
  tested;
- the longest measured time from accepting a reboot to a readable Device
  Identity report;
- measured validation, setup, scheduling, cleanup and response-preparation
  overhead, the bounds for each reboot-cleanup phase, and the resulting cutoff
  margin before `operation_ms`;
- tested clock-stretch and target-delay behavior; and
- maximum concurrent-channel load on the USB IN path.
