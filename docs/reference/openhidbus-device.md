# OpenHIDBus device implementation reference

This guide describes one way to implement OHBP adapter firmware. The
[protocol reference](openhidbus-protocol.md) defines the requirements for
interoperability.

Numbers marked *unmeasured* are starting points, not test results.

## Contents

- [USB handling](#usb-handling)
- [Running a request](#running-a-request)
- [Shared hardware](#shared-hardware)
- [Stopping safely](#stopping-safely)
- [Sessions](#sessions)
- [Reboot and watchdog](#reboot-and-watchdog)
- [Suspend](#suspend)
- [Board documentation](#board-documentation)

## USB handling

**Feature reports.** Handle control requests separately from bus work, so that a
long transfer or a held bus never blocks them. A useful target is to answer
within 50 ms (*unmeasured*). Copy INFO under a lock, or swap complete buffers,
so that a read never mixes old and new values.

**Receiving.** Process Output reports in the order in which USB delivers them.
Keep one assembly buffer per channel of `max_message_size` bytes.

**End of a response.** The host can send its next request after it has received,
reassembled and validated the complete response. This may be before firmware
handles the transmit-complete interrupt. Clear the busy state when committing
the final frame to the IN endpoint. Keep that frame intact while accepting
the next request.

**Sending.** Queue at most one frame per channel at a time. Serving ready
channels in turn is a useful local scheduling policy, but v1 does not require
a particular fairness algorithm. If a response cannot be delivered in full,
follow the last paragraph of
[Transport failures](openhidbus-protocol.md#transport-failures).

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

Update INFO before queuing the response, so that a host that reads INFO right
after the response sees the final state.

Keep INFO snapshots internally consistent when state or counters change during
a read. Counter updates must not delay bus work, cleanup or response
preparation.

## I²C acquisition and stretching

Before the initial START, use the controller's line-state checks to wait for
a free bus. Leave the stretch timer off. At the cutoff, return `BUS_BUSY`
without generating START if cleanup is safe, or `INTERNAL` otherwise. Do not
try to free a stuck bus by clocking it; that can alter target state.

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

If setup fails, nothing has happened on the bus:

| Result of setup | Status | State |
| --- | --- | ---: |
| Stopped by the deadline or suspend; safe state established | `BUS_TIMEOUT` | 0 if the committed clock and routing are verified; otherwise 1 |
| A request setting failed; committed clock and routing confirmed | `BUS_ERROR` | 0 |
| Committed clock or routing not confirmed | `BUS_ERROR` | 1 |
| Controller cannot be made safe | `INTERNAL` | 1 |

Counts are zero in every case. Inhibition here is a conservative choice; when
cleanup is safe and shared hardware is not unsafe, the protocol also permits
leaving the channel ready if the clock or routing cannot be confirmed. Any later
bus work must still use the committed clock and correct routing.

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
keeps its contents through every reset cause that the adapter supports. If it
does not, use other storage. Counting up is safer than switching between two
values, because one USB reset can be followed by more than one new session.

**Ending a session.** Stop active work, clear buffers and sequence history, and
return each channel to its startup state before accepting new Output.

## Reboot and watchdog

- Start the reboot from the status-stage-complete callback, not when the data
  arrives. Otherwise the host may see its write fail.
- Limit the time spent on cleanup. A stuck bus must not prevent the reboot.
- Measure the detach interval on the target board, and verify USB-stack removal
  before re-enumeration on the hosts and hubs being supported.
- Hung firmware cannot act on a reset or reboot request, so use a hardware
  watchdog. Its restart should detach and reattach like a requested reboot.

## Suspend

Finish active work only if the USB suspend power budget allows it. Otherwise
abort it and clean up before reducing power. Keep a prepared response in memory
that stays powered. If memory is lost, detach and reattach.

## Board documentation

State the following for each board:

- clock tolerance, and pin levels while unpowered and during reset;
- SPI select setup and hold times, and gaps between bytes;
- which channels share hardware;
- the measured reboot detach interval and the host OS, controller and hubs
  tested; and
- the longest measured time from accepting a reboot to a readable Device
  Identity report.
