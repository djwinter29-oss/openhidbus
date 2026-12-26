# OpenHIDBus host implementation reference

Practical advice for writing host software that follows the
[protocol reference](openhidbus-protocol.md). Nothing here is a protocol rule, so
feel free to do it differently. If the two disagree, the protocol wins.

Numbers marked *unmeasured* are starting points, not test results.

## Contents

- [Opening an adapter](#opening-an-adapter)
- [Preparing a channel](#preparing-a-channel)
- [Sending requests](#sending-requests)
- [Reading results](#reading-results)
- [Handling failures](#handling-failures)
- [Detecting a session change](#detecting-a-session-change)
- [Sharing and handover](#sharing-and-handover)
- [Recovery](#recovery)
- [Access and logging](#access-and-logging)

## Opening an adapter

- Follow [Discovery](openhidbus-protocol.md#discovery). The report structure can
  be checked from the raw report descriptor or from the capabilities that the
  operating system has parsed.
- Where USB descriptors are visible, also check the
  [interface and endpoint properties](openhidbus-protocol.md#interface-and-endpoints).
- Use the data report ID to identify a channel. The I²C target address or SPI
  chip select identifies a peripheral on that channel, not the channel itself.
- This guide covers version 1 only. Reject an unsupported protocol version
  during discovery, before reading channel INFO or sending Output.
- Report why a candidate was rejected. A rejected candidate may be an unrelated
  device, so do not reset or reboot it. A USB reset is reasonable only for an
  adapter you already know that has stopped responding.
- If channels keep showing different `session_id` values, stop after a few
  attempts. Discovery attempts must be bounded.
- Do not rely on a USB serial string to be present or unique. If several
  adapters match, ask the user to choose.

## Preparing a channel

Read INFO after discovery. The state tells you what the channel can do, not
how it got there. Confirm ownership and exclude old traffic before sending
commands.

| State | Suggested action |
| --- | --- |
| 0: Ready | Check the clock. In a new session, set the intended rate even if it already matches. |
| 1: Inhibited | If the stream is synchronized, try a channel reset and verify INFO, or leave the channel unused. |
| 2: Resetting | Send nothing. Wait a bounded time for the reset to finish or stop. Recheck INFO before proceeding. |
| 3: Clock required | Set a rate that suits every device on the bus. |

After a clock or reset command returns `OK`, check INFO as required by the
[protocol](openhidbus-protocol.md#channel-states). A different `session_id`
detects a session change; unexpected state 3 calls for the same recovery, but
does not identify exactly when a change happened. If the check fails for another
reason, leave the channel unused for bus work; limit recovery attempts.

Clock values are nominal. Leave margin for the adapter's stated clock tolerance
and for each target's electrical limits. For SPI, INFO does not list the
available rates, so the host cannot check that a returned rate is the highest
one possible. It can check that the rate is not above the request, is within
`min_hz` to `max_hz`, and is `max_hz` when the request was at or above it.

## Sending requests

**Limits.** Check requests against INFO before sending. The adapter discards an
oversized message without a response.

**Wait time.** Set a finite, backend-specific wait of at least `operation_ms`
plus the USB delivery time expected for that backend. Allow at least one
polling interval for each Output frame still pending and each Input frame
expected, then add time for other channels, operating system buffering and
scheduling. For example, two Output frames and three Input frames at a 1 ms
interval need at least 5 ms more than `operation_ms`. OHBP sets no
protocol-wide upper bound for USB delivery, so this timeout is a host policy,
not an adapter delivery deadline. If it expires, treat the request as a
transport failure; the missing response alone does not prove that the adapter
missed `operation_ms`. Exclude time during which the host has suspended the
adapter; suspend time does not count toward the response wait.

**Input queue.** Operating systems buffer a limited number of Input reports and
may drop reports when the buffer is full. Limit concurrent requests so that all
their responses fit at once:

```text
sum of ceil(max_message_size / 60) over outstanding requests
    <= Input reports the backend can hold
```

Linux `hidraw`, for example, has a 64-entry ring per open handle. It holds 63
unread reports and drops further ones without telling the reader. That is enough
for three outstanding requests with 18-frame responses. If the capacity is not
known, send one request at a time on the whole interface. Reading continuously
in a dedicated thread also helps.

## Reading results

- I²C `OK` means that the device ACKed. It may still be busy inside, for example
  with an EEPROM write.
- SPI `OK` does not show that a device was there or accepted the data.
- After an I²C failure, the device may still hold the bus and may have acted on
  the request, even if both counts are zero.

## Handling failures

When sending a request fails, what the host knows decides the next step:

| What the host knows | Meaning | Next step |
| --- | --- | --- |
| END did not reach the adapter and cannot still arrive; no old frame can arrive after the next START | Not executed | Send a new request; its START replaces any partial message |
| END may have reached the adapter or may still arrive, or old frames cannot be excluded | Stream not safe to reuse yet | Keep waiting for a valid response; do not send a replacement |
| No valid response arrives in time | Completion unknown | Handle as a [transport failure](openhidbus-protocol.md#transport-failures) |

After a transport failure on one channel, the host can keep using the others and
start a new session when convenient. Until then, it drops any Input that arrives
for the failed channel.

Report a completion-unknown operation to the application, which knows whether
the operation is safe to repeat. `DUPLICATE` means this copy did not execute,
but an earlier request with that sequence may have. If that earlier request may
be a copy of the same operation and its outcome is unknown, the operation
remains completion unknown; do not replay it automatically. If the earlier
request is known to be unrelated, the rejected operation did not execute. After
`BUS_BUSY` or `RESOURCE_BUSY`, the request did not execute and may be submitted
as a new request with a new `seq`.

After a valid `INTERNAL` response, a channel reset may recover the channel if
it is safe to attempt. Use the channel again only after reset returns `OK` and
INFO confirms the expected session, state and clock. Reset does not reveal the
original operation's outcome. If reset cannot safely be attempted or verified,
leave the channel unused.

## Detecting a session change

A USB reset can go unnoticed by the application. An open handle does not prove
continuity. Test how the chosen backend handles pending writes and buffered
Input across resets; this behavior is unverified for Linux `hidraw`.
For a System Reset, USB-stack removal does not guarantee that the application
receives a removal notification.

- Use reset and removal events where the platform has them.
- Compare `session_id` whenever you read INFO: when opening or
  resuming the adapter, and after every clock or reset command.
- Treat unexpected state 3 or `CLOCK_NOT_SET` as a possible session change.

On a session change:

1. stop all channels and forget cached INFO and clocks;
2. cancel or wait for old writes, including System Reset, and discard buffered
   Input;
3. repeat discovery and set each clock again, even if INFO shows state 0 and the
   right rate. A late clock command from before the change can cause that.

A matching `session_id` or a higher `seq` does not prove that old traffic is
gone. If the backend can't exclude it, leave the channels unused.

## Sharing and handover

The adapter can't tell programs apart, so only one should own the interface at a
time. A new owner can continue in the current session only if:

- no request from an earlier owner is unanswered or still waiting to be sent;
- no Input from an earlier owner can be mistaken for its own; and
- the channels it uses have had no transport failure.

It then checks each channel's state and clock. If its first request gets
`DUPLICATE`, that request did not run, and a different `seq` avoids the clash.
Options, simplest first:

| Method | Suits |
| --- | --- |
| Start a new session and exclude old traffic | Any case, including an unknown earlier owner |
| Keep one process open that serves all clients (a broker) | Several programs, or frequent short commands |
| Clean handover | Programs that run one after another and cooperate |
| Verified takeover | Taking over after a crash when earlier traffic can be excluded |

**Clean handover.** The earlier owner has received a valid response to every
request, has no Output queued and has had no transport failure. It passes this
on in a way that the new owner can trust, such as a lock held throughout. An
empty Input queue is not enough evidence.

**Verified takeover.** With exclusive access, continue in the same session
only if the backend can establish that no earlier request is outstanding or can
still reach the adapter on the stream to be used, and that no earlier Input can
be mistaken for new Input. Do not reuse channels with a known transport failure.
A quiet interval, an empty Input queue, or matching `session_id` values are not
proof: `operation_ms` bounds response preparation, not delivery.

If the backend cannot establish these conditions, start a new session and
exclude stale reports before using the affected stream, or refuse to use it.
Known, independently tracked requests on other channels need not finish first.
A new session alone does not exclude host-buffered traffic. Unresolved
operations from the earlier owner stay completion unknown and are not replayed.

## Recovery

| Problem | What helps |
| --- | --- |
| State 1, `INTERNAL` or `CONTROLLER_INHIBITED` | [Channel reset](openhidbus-protocol.md#channel-reset) |
| Channel reset fails | [System Reset](openhidbus-protocol.md#system-reset-report-0x02). After `RESOURCE_BUSY`, the channel reset can also be tried again |
| Transport failure | A new session, for example through a System Reset |
| Adapter doesn't respond or doesn't come back | USB reset, then a manual power reset |
| I²C keeps returning `BUS_BUSY` | A device may be holding the bus. No reset here is guaranteed to free it |

Suggested policy:

- Try a channel reset up to three times if it returns `RESOURCE_BUSY`
  (*unmeasured*).
- Before a reboot, let requests on healthy channels finish. If every channel is
  affected, stop them all at once.
- Reboot only when the user has asked for it or has agreed to it in advance as a
  recovery policy, because it interrupts every channel.
- For a recovery reboot with unresolved channel traffic, follow the
  [ownership and reboot rules](openhidbus-protocol.md#usb-sessions): stop
  channel Output, exclude earlier queued reboot writes, and fence old traffic
  before using the new session. Unresolved requests remain completion unknown.
- Wait up to 5000 ms for the adapter to return (*unmeasured*), and make this
  configurable. Start timing when the write completes or fails.
- After a manual power reset, ask the operator to confirm that power was
  removed. Enumeration alone does not show it. If the channel still fails, stop.
- If the reboot write is not confirmed and no usable new session appears, try
  one authorized host-driven USB reset before requesting manual power reset.

What the reboot write tells the host:

| Result of the write | Next step |
| --- | --- |
| Completes | The reboot was accepted; wait for a new session |
| Stalls | This write was not accepted. Read report `0x02`. `Rebooting` or a disconnect: wait for a new session. `Ready`: the reboot was refused |
| Times out or fails in another way | Wait for a new session; do not write again |

Before using the returned device, establish that it is the intended adapter, for
example by a unique serial string together with its USB port path. Neither is
enough alone. If this is unclear, ask the user, or stop if the system is
unattended.
A new session shows that communication is back, not that the adapter restarted:
an ordinary USB reset starts one too.

## Access and logging

- Limit access to the HID device with operating system permissions or a broker.
  Anyone who can open it can drive the buses and reboot the adapter.
- Do not treat VID/PID, the protocol signature, names or serial strings as
  authentication. Require user selection or trusted configuration before
  accessing a bus, especially when several candidate adapters are present.
- Do not log bus payloads by default.
