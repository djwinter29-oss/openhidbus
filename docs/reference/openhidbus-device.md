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

For the optional [count-prefixed
read](openhidbus-protocol.md#count-prefixed-read), decode the request sentinel
before calculating lengths or checking limits, and reserve storage from INFO
limits, not `0xffff`. The controller must read Count and choose its ACK or NACK
within the same transaction. If it cannot NACK an invalid Count without clocking
data bytes, do not advertise this feature.

The [read-direction probe](openhidbus-protocol.md#read-direction-address-probe)
has no payload or data clocks, and its write sentinel is not a length. Check
that STOP actually completed after ACK: the target may hold SDA low even
after the controller releases it. Do not clock a byte to free the line.
Report `BUS_ERROR` if STOP fails before the cutoff but the adapter has stopped
and released its line drives; use `BUS_TIMEOUT` if the cutoff stops the attempt,
or `INTERNAL` if safe state cannot be established. A safe adapter state does
not mean the target released the physical bus. For later transfers, report
`BUS_BUSY` only if the cutoff or suspend abort stops bus acquisition before
START and cleanup is safe. Distinguish [waiting for shared hardware and
unsafe cleanup](openhidbus-protocol.md#time-limits). Consider this risk before
advertising the feature, and document any board-level way to reset or
power-cycle targets.
Neither feature is claimed to exist in reference firmware.

`operation_ms` covers validation, waiting, execution, cleanup and preparing the
response when one is required and the session continues. Stop bus work early
enough to leave time for cleanup and the response.
The protocol timing inequalities include nominal clocking and configured SPI
waits. Choose limits so that the largest transfer at the slowest clock also
leaves room for setup and scheduling before the cutoff, and for cleanup and
response preparation afterward.

Publish a command's result in this order:

1. finish cleanup or establish the required failure state;
2. assemble the complete response privately;
3. mark the response prepared and publish the final state and counter changes
   together as one atomic commit;
4. make its frames available to the IN path; and
5. clear the channel busy state when the final frame is committed.

A response counts as prepared at step 3, not while it is being assembled. That
commit includes a fault response's `counter_faults` increment and must happen
within `operation_ms`. An INFO read that overlaps it returns the snapshot from
before or after; later reads include the change. Do not modify the response
until its final frame is committed. USB delivery can still fail after
preparation.

**Other events.** INFO can change for other reasons while a response is pending:

- When shared hardware becomes unsafe, publish state 1 at once. Do not delay it
  to keep an older snapshot consistent, and do not let an older response restore
  state 0.
- When committing a command's result, keep discards and other updates that
  happened in the meantime.
- Count each confirmed event once. If you track it privately first, do not add
  it again at publication.

**When to publish counters.** The protocol defines the
[shared](openhidbus-protocol.md#counters),
[I²C](openhidbus-protocol.md#i²c-counter-rules) and
[SPI](openhidbus-protocol.md#spi-counter-rules) counting rules. In practice:

| Counter | Publish |
| --- | --- |
| `counter_controls` | When the control command begins execution |
| `counter_transactions` | At START for I²C; when execution begins for SPI |
| `counter_tx_bytes`, `counter_rx_bytes`, `counter_faults` | In the commit that marks the response prepared |
| `counter_discards` | When the report, frame or message is dropped, but not after accepting a System Reset |

Hold a transfer's byte counts privately until its response is final. Publishing
them earlier would leave a total that cannot be taken back. If no response is
prepared, add neither byte count. If the commit does not fit the preparation
budget, increase `operation_ms` or do less work before it.

**Channel reset.** Publish state 2 when the reset begins execution, never when
it is rejected. If shared hardware becomes unsafe during the reset, publish
state 1 on every dependent channel instead. The reset may continue only while
that is safe, and it must then make the hardware safe and restore the committed
clock and SPI settings after that event. Restore the committed values, not the
session defaults.

| Reset fails because | Status |
| --- | --- |
| It gives up early | `BUS_ERROR` |
| The cutoff or a suspend abort stops it | `BUS_TIMEOUT` |
| The safe state cannot be established | `INTERNAL`, whatever failed first |

Publish the final state before making the response available. If hardware
becomes unsafe after the reset completes, keep the affected channels in state 1
and still send the `OK` unchanged: it reports that the reset completed, not that
the hardware is safe at delivery. See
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

Every SPI channel accepts
[`SET_CONFIG`](openhidbus-protocol.md#spi-configuration), even without optional
features, so reserve at least 15 message bytes. Validate the whole request
before changing anything: length, reserved bits, polarity, delays and timing.
Check each capability separately. An unsupported polarity accepts only the fixed
mask from INFO, and unsupported settings and delays accept only zero. Word delay
`0xff` appears only in INFO, never in a valid request.

Keep the previous settings until the new ones have been applied:

- On success, publish all fields together before `OK`. The pins themselves need
  not change simultaneously.
- On failure, keep the previous settings in INFO and restore them before later
  bus work. If safety cannot be established, return `INTERNAL`.
- Count one control per executed command, not one per field.

Configuration does not satisfy state 3's clock requirement. Clock and reset
commands keep the SPI settings; a new USB session restores the board's default
polarity and the session defaults.

**Selects.** Choose default polarity to match the peripherals fitted to the
board, where they are known. With the wrong default, a peripheral is selected
from startup until the host corrects it. Apply polarity changes with selects
inactive and without SPI clocks.

When automatic select is disabled, drive every adapter-controlled select
inactive; do not tristate it. An external device may still be selected, so check
that reconfiguring the controller, changing the clock or switching pin routing
does not toggle SCK. The protocol allows only edges that [move SCK to its idle
level](openhidbus-protocol.md#chip-select-polarity-and-disable).

**Three-wire mode.** Use the board-defined shared pin. Release it before read
clocks, and on completion or failure. Do not generate extra turnaround clocks or
transmit `fill` during a read.

**Delays.** Fit post-transfer and word delays, direction switching, setup and
cleanup within the cutoff and deadline. Word delay includes the half-duplex
write-to-read boundary but not the final byte. Post-transfer delay follows the
final byte even when automatic select is disabled. On abort, skip remaining
waits and follow the [SPI cleanup order](openhidbus-protocol.md#spi-errors).

## Shared hardware

This setup sequence applies to I²C transfers and SPI exchanges on a ready
channel. Clock, reset and `SET_CONFIG` follow their own
[state transitions](openhidbus-protocol.md#channel-states).

After acquiring a shared controller:

1. check again that the channel is not inhibited;
2. set the channel's committed clock, pin routing, committed SPI settings where
   applicable, and request settings, and confirm them; and
3. only then start I²C bus acquisition or the SPI exchange.

Setup failure precedes I²C START and SPI data clocks. With automatic select
disabled, record one alignment edge only if setup reached alignment and SCK
differed from CPOL. Neither byte counter advances. SPI counts the exchange
at execution entry; I²C counts nothing without START.

If cleanup cannot establish the safe state, return `INTERNAL` regardless of the
first failure. Otherwise use the first failure to select the status. For
example, if the cutoff stops setup and routing remains unconfirmed, return
`BUS_TIMEOUT`. If routing verification failed first, return `BUS_ERROR` even if
cleanup reaches the cutoff.

| Result of setup | Status | State |
| --- | --- | ---: |
| Cutoff or suspend abort stopped setup first | `BUS_TIMEOUT` | 0 if the committed clock, routing and any SPI settings are verified; otherwise 1 |
| Configuration failed first | `BUS_ERROR` | 0 if the committed clock, routing and any SPI settings are verified; otherwise 1 |
| Controller cannot be made safe | `INTERNAL` | 1 |

Counts are zero in every case. This strategy inhibits the channel whenever its
committed clock, routing or SPI settings cannot be confirmed. The protocol also
permits state 0 after safe cleanup, but then the adapter must confirm them all
before later bus work.

If the shared hardware itself becomes unsafe, inhibit every channel that depends
on it, not only the one whose setup failed. Waiting requests on those channels
receive `CONTROLLER_INHIBITED`. Switching shared hardware must not replace
another channel's committed settings.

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
selected. Record [progress at the sampling edge](openhidbus-protocol.md#spi-errors),
not from a queued DMA byte or an idle-restoration edge. Follow the abort
sequence. If the adapter cannot establish the required safe state, report
`INTERNAL` and inhibit the affected channel.

## Sessions

**`session_id`.** One simple method is a counter in reset-surviving memory:

- increase it once each time a session starts, skipping zero;
- write it atomically, and protect it with a check value;
- publish the same unsigned 16-bit value in Device Identity and every channel's
  INFO before accepting requests; and
- after power loss, start from any nonzero value.

Increment at session start, not when a reboot is requested, so that USB resets,
reboots and watchdog resets are all covered. Check that the value survives every
reset that keeps power, including MCU and watchdog resets; ordinary RAM is not
enough if any of them erases it. Counting up is safer than toggling between two
values, because one USB reset can be followed by several sessions. Wrap 65535 to
1. A channel reset does not change the value.

**Ending a session.** Do this in order:

1. stop active work, cancel or invalidate pending OUT and IN transfers and DMA,
   and clear buffers and history;
2. make sure stale callbacks cannot clear or publish new state, for example by
   tagging queued work with a session number;
3. restore each channel's startup state and SPI defaults, and publish matching
   session IDs in Device Identity and INFO; and
4. only then accept Output, unless an accepted System Reset is in progress.

## Reboot and watchdog

- Start the reboot from the status-stage-complete callback, not when the data
  arrives. Otherwise the host may see its write fail.
- Keep [accepted reboot state](openhidbus-protocol.md#system-reset-report-0x02)
  separate from per-session state. Unlike a pending control transfer, it
  survives USB reset and reconfiguration before detach. Do not reopen the
  channel paths, clear `Rebooting` or restart teardown timers in those callbacks.
- Give bus cleanup, endpoint/DMA fencing and reset preparation separate finite
  bounds. When a cleanup bound expires, continue teardown and reboot; a stuck
  bus must not extend or prevent the accepted reboot.
- Measure the detach interval on the target board, and verify USB-stack removal
  before re-enumeration on the hosts and hubs being supported.
- Hung firmware cannot act on a reset or reboot request, so use a hardware
  watchdog. Its restart should detach and reattach like a requested reboot.

## Suspend

Keep a complete but unstarted request, its validation state, the channel's busy
state and the remaining time across suspend, and continue after USB resumes.
Keep a prepared response in memory that stays powered. Keep partial Output only
while the session is active and the channel state is valid.

Finish active work only if the USB suspend power budget allows it. Otherwise,
abort it and clean up before reducing power.

If any required request, response, channel state, partial message or callback
generation is lost, detach and reattach instead of continuing.

Do not rely on remote wakeup to deliver a prepared response. Hold the response
until the [host resumes USB](openhidbus-protocol.md#suspend-and-resume).

## Board documentation

State the following for each board:

- clock tolerance, and pin levels while unpowered and during reset;
- SPI select setup and hold times, and gaps between bytes;
- default SPI select polarity, the three-wire shared pin, supported
  configuration features and measured delay behavior;
- which channels share hardware;
- the board-specific conditions under which an inhibited channel reset can be
  attempted safely, and the conditions that cause `CONTROLLER_INHIBITED` or
  `RESOURCE_BUSY`;
- the measured reboot detach interval and the host OS, controller and hubs
  tested;
- the longest measured time from accepting a reboot to a readable Device
  Identity report;
- measured validation, setup, scheduling, cleanup and response-preparation
  overhead, the bounds for each reboot-cleanup phase, and the resulting cutoff
  margin before `operation_ms`;
- tested clock-stretch and target-delay behavior; and
- maximum concurrent-channel load on the USB IN path.
