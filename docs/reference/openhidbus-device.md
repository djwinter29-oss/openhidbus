# OpenHIDBus device implementation reference

This guide describes one way to implement OHBP adapter firmware. The
[protocol reference](openhidbus-protocol.md) defines the requirements for
interoperability.

Numbers marked *unmeasured* are starting points, not test results.

## Contents

- [USB handling](#usb-handling)
- [Running a request](#running-a-request)
- [I²C acquisition and stretching](#i²c-acquisition-and-stretching)
- [Shared hardware](#shared-hardware)
- [Stopping safely](#stopping-safely)
- [Sessions](#sessions)
- [Reboot and watchdog](#reboot-and-watchdog)
- [Suspend](#suspend)
- [Board documentation](#board-documentation)

## USB handling

**Feature reports.** Handle control requests separately from bus work, so that a
long transfer or a held bus never blocks them. A useful target is to answer
within 50 ms (*unmeasured*). Prefer copying from or swapping a complete
immutable INFO snapshot. If synchronization is necessary, use only a bounded,
non-waiting critical section that cannot wait for bus work or another task.
Never let a read mix old and new values.

Do not block a USB callback while waiting for another task, interrupt path,
channel lock, controller lock, DMA completion, resource acquisition, bus
cleanup or an operation deadline. A bounded, non-waiting critical section may
copy a snapshot or mark queued state. Otherwise copy or enqueue bounded work
so the callback does not depend on bus progress.

For System Reset, validate the data stage. Stall an invalid action, a nonzero
reserved byte, a wrong-length transfer or any further write after acceptance.
For a valid write, mark a reboot as pending and return from the callback. The
reboot is accepted only when the status stage completes, so start bus teardown
and the reboot from that callback. If the status stage does not complete, for
example because a new SETUP packet or a USB reset arrives first, clear the
pending reboot.

**Receiving.** Process Output reports in the order in which USB delivers them.
Before advertising INFO, reserve an assembly buffer large enough for the
channel's full `max_message_size`, including the largest partial request that
must survive suspend. Do not advertise limits that the firmware cannot retain.

**End of a response.** The host can send its next request after it has received,
reassembled and validated the complete response. This may be before firmware
handles the transmit-complete interrupt. When committing the final frame to
the IN endpoint, make sure the [duplicate history](openhidbus-protocol.md#sequence-numbers)
is current before clearing the busy state. Keep that frame intact while
accepting the next request.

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

In this strategy, private assembly does not yet mark the response prepared.
The commit is the preparation event: for a fault response it includes the
`counter_faults` increment. An INFO read overlapping the commit sees a
consistent snapshot from before or after it; a read after the commit sees the
increment, subject to later counter changes. The commit must fit within
`operation_ms`. Retain the prepared response as immutable data until its final
frame is committed. USB-frame commitment and delivery remain separate; they
can still fail after preparation.

A later INFO read can reflect events after the command completed. In particular,
publish state 1 if shared hardware becomes unsafe, even while a response is
pending; do not let an older response restore state 0. Discard events and other
independent counter changes can also occur during delivery. An INFO snapshot
need not describe only the operation whose response is pending.

Record confirmed counter events as they occur. Count each event once, subject
to the counter's wrapping or saturation rules. Recording an event in
request-local state does not publish it; once it is committed to INFO, do not
apply it again. If committing a command's state and counters together, merge
any independent updates without losing them. Publish each INFO snapshot
consistently, without delaying required safety updates to preserve an earlier
response's generation.

Hold a transfer's written-byte count in request-local state until its final
`write_count` is known. If that is `0xffff`, add nothing to `counter_tx_bytes`,
as the [counter rules](openhidbus-protocol.md#diagnostic-counters) require.
Publishing bytes as they go would leave a total that cannot be taken back.
Likewise, add the final normal `write_count` or `read_count` only in the commit
that marks the response prepared. If no response is prepared because the session
ends or transport prevents preparation, add neither byte count.

An INFO read and a snapshot commit may run concurrently, but a reader must
never observe mixed generations. Counter publication must fit the bounded
response-preparation portion of `operation_ms`; otherwise advertise a larger
`operation_ms` or reduce the work performed before the commit.

For a channel reset, publish state 2 when reset execution begins. Do not publish
state 2 if the request is rejected before execution. If shared hardware becomes
unsafe during recovery, publish state 1 for every dependent channel, including
the one being reset. If recovery continues, establish safety and restore the
committed clock again after that event before reporting success. Publish the
reset's final state before making its response available, unless shared hardware
has become unsafe since the reset completed. If it has, keep the affected
channels in state 1 instead. Send a prepared `OK` response unchanged; it
reports a completed reset, not the safety of the hardware at delivery. See
[Shared hardware](openhidbus-protocol.md#shared-hardware) and
[LC-083 to LC-086](openhidbus-conformance.md#request-lifecycle).

**Compatibility and rollout.** These reset-ordering clarifications change no
wire encoding or protocol version, and v1 has no negotiation for them. An
implementation using a different ordering needs to be updated before claiming
conformance to the clarified contract. Check affected firmware and host
recovery behavior, document the firmware releases that include the change, and
test the relevant scenarios on each supported combination. The version byte
alone cannot distinguish earlier behavior. No implementation compatibility
or hardware validation is established by this guidance.

The same applies to the counter rules. The protocol's
[revision history](openhidbus-protocol.md#revision-history) lists every change
to check firmware against.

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

## Shared hardware

This setup sequence applies to I²C transfers and SPI exchanges on a ready
channel. For clock and reset commands, follow their own
[state transitions](openhidbus-protocol.md#channel-states).

After acquiring a shared controller:

1. check again that the channel is not inhibited;
2. set the channel's committed clock, pin routing and request settings, and
   confirm them; and
3. only then start I²C bus acquisition or assert an SPI select.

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

## Stopping safely

To establish the protocol's [safe state](openhidbus-protocol.md#status-values)
after an abort or reset, check that:

- the controller and its DMA are idle, and no late completion can still arrive;
- for I²C, SDA and SCL are released; and
- for SPI, the clock has stopped and every select is inactive.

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
- publish it in every channel's INFO before accepting requests; and
- after power loss, start from any nonzero value.

Increasing it at session start, rather than when a reboot is requested, handles
USB resets, reboots and watchdog restarts in the same way. Check that the memory
keeps its contents through every reset cause that the adapter supports. If any
reset cause can erase the counter while power remains present, ordinary RAM
alone cannot guarantee the required `session_id` transition. Use storage that
survives every such reset path, including watchdog and other MCU reset paths.
Counting up is safer than switching between two values, because one USB reset
can be followed by more than one new session.

**Ending a session.** Stop active work. Fence the USB endpoints and DMA before
publishing the next session: cancel or invalidate pending OUT and IN work,
clear buffers and sequence history, and ensure stale transfer-complete
callbacks cannot clear or publish new-session state. Tag callbacks or queued
work with the session/request generation, or otherwise prove that it cannot
affect newer work.

Then return every channel to its startup state, publish the new `session_id`,
and accept new Output only after the old endpoint and callback paths are
fenced.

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
