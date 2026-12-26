# OpenHIDBus host implementation reference

This guide describes one way to implement OHBP host software. The
[protocol reference](openhidbus-protocol.md) defines the requirements for
interoperability.

Numbers marked *unmeasured* are starting points, not test results.

## Contents

- [Opening an adapter](#opening-an-adapter)
- [Validating Feature reports](#validating-feature-reports)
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

## Validating Feature reports

Check every Feature report before using any field. HID APIs differ in how they
expose report IDs. Before protocol validation, reconstruct the canonical
64-byte OHBP report by placing a separately supplied report ID in byte 0; do
not shift a buffer that already contains it. Do this for interrupt reports too:

```text
if backend returns 63 data bytes and a separate report ID:
    canonical_report = report_ID || data
else if backend returns 64 bytes:
    canonical_report = returned_buffer
else:
    reject the report
```

Then check each Feature report in this order. A value parsed from the
descriptor does not replace these checks:

1. require the exact 64-byte report length;
2. require the expected report ID;
3. validate the layout-specific signature, protocol version, enumerations,
   counts, limits, ranges, reserved fields and arithmetic;
4. reject nonzero reserved bytes; and
5. for Identity or INFO, use only one consistent snapshot from a completed
   read.

An invalid Device Identity rejects the interface before any Output write. An
invalid channel INFO excludes only that channel. An invalid System Reset status
does not confirm a reboot, refusal or channel state. See
[Feature reports](openhidbus-protocol.md#feature-reports),
[Device Identity](openhidbus-protocol.md#device-identity-report-0x01),
[Channel INFO](openhidbus-protocol.md#channel-info) and
[System Reset](openhidbus-protocol.md#system-reset-report-0x02).

## Preparing a channel

Read INFO after discovery. INFO can change before a response arrives, so no
state proves that the channel is idle. Before sending any command in the table,
confirm ownership, exclude old traffic and check that no request is outstanding
on that channel.

| State | Suggested action |
| --- | --- |
| 0: Ready | On a channel this host has already cleaned and verified, use the committed clock or set the intended rate. During fresh-session discovery, require proof that no old request or response can still arrive before treating state 0 as usable. |
| 1: Inhibited | If the stream is synchronized and a reset is safe to try, reset the channel and verify INFO, or leave it unused. |
| 2: Resetting | Send nothing. Wait a bounded time for the reset to finish or stop. Recheck INFO before proceeding. |
| 3: Clock required | Set a rate that suits every device on the bus. |

State 1 can appear while a reset is still running. If the reset is outstanding,
keep waiting for its response; do not send another request on that channel.

After a clock or reset command returns `OK`, check INFO as required by the
[protocol](openhidbus-protocol.md#channel-states). A different `session_id`
detects a session change; unexpected state 3 calls for the same recovery, but
does not identify exactly when a change happened. If the check fails for another
reason, leave the channel unused for bus work; limit recovery attempts. An `OK`
reset response does not override a later INFO state 1.

Clock values are nominal. OHBP v1 does not report clock tolerance in INFO. If
the board or deployment documents a tolerance, leave margin for it and for each
target's electrical limits.

Check the rate in every `OK` clock response, and treat a violation of these
checks as a [transport failure](openhidbus-protocol.md#transport-failures).

For [I²C](openhidbus-protocol.md#i²c-clock), the returned rate must equal the
requested rate.

For [SPI](openhidbus-protocol.md#spi-clock), compare the returned rate with the
request and the channel's pre-command INFO:

- It must be within `min_hz` to `max_hz` and no higher than the requested ceiling.
- If the ceiling is at least `max_hz`, the rate must equal `max_hz`.
- If the ceiling includes the current `clock_hz`, the rate cannot be lower
  than that clock. Requesting exactly the current rate must preserve it.

INFO does not list every supported SPI rate, so these checks cannot always prove
that the adapter selected the highest possible rate.

## Sending requests

**Limits.** Check requests against INFO before sending. The adapter discards an
oversized message without a response.

**Sequence state.** Track at most one outstanding request per channel. Keep
the last `seq` sent on each channel, including a request that received
`DUPLICATE`. Choose a nonzero value different from the preceding request's
`seq`, for example by incrementing and wrapping from `0xffff` to 1. The
[adapter's duplicate check](openhidbus-protocol.md#sequence-numbers) does
not replace this host check. Preserve sequence state across
[handover](#sharing-and-handover). Recovering the channel does not resolve
the outcome of a timed-out operation.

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

Keep these deadlines separate in host state:

```text
adapter preparation limit = operation_ms
host response deadline    = operation_ms + backend USB-delivery allowance
backend I/O deadline      = the backend operation's own bounded wait
```

The backend deadline is not an adapter timing guarantee. It is the point at
which one read or write call stops waiting. A host may need multiple bounded
backend calls to reach the response deadline. A backend timeout before then
means only that the host should keep waiting. Once the response deadline
expires, declare the transport failure, even if a response could still arrive
later.

If the device disconnects or the handle becomes invalid, stop waiting at once.
Every outstanding request on that handle is completion unknown. A disconnect
also ends the USB session. Do not treat reports read through a newly opened
handle as responses to those requests.

For a write-call timeout, first classify END delivery. If the backend proves
that END was not submitted and no queued frame can still reach the adapter,
the request did not run and a fresh request may replace the partial message.
Otherwise END may be queued or may have reached the adapter: keep waiting and
do not submit a replacement.

**Input queue.** Operating systems buffer a limited number of Input reports and
may drop reports when the buffer is full. If the queue is empty before the
requests are sent, this conservative check reserves enough space for every
complete response:

```text
sum of ceil(max_message_size / 60) over outstanding requests
    <= Input reports the backend can hold
```

Once traffic is in flight, count each frame only once: already buffered frames
plus the maximum remaining response frames that could still arrive must fit in
the total queue capacity. Account separately for any other reports that could
arrive, including during recovery or ownership changes. Equivalently, the
remaining arrivals must fit in the capacity left after buffered frames.

The check is not proof that a particular backend preserves every report. If
capacity or buffered traffic cannot be established, one request at a time on
the whole interface reduces pressure but does not guarantee that even one
response fits. Read continuously, report the limitation, and do not claim
lossless handling without evidence. If lossless handling is required and cannot
be established, do not use that backend for the operation.

For example, an opt-in check with a virtual device on one Linux kernel found
that each `hidraw` handle held 63 unread reports and dropped newer ones. That is
room for three 18-frame responses. The
[test notes](../../tests/conformance/README.md#evidence-so-far) record the kernel
version and what the check covered. Other kernels and backends may differ, so
check the one you use.

If the backend reports a queue overflow or an Input report is provably lost,
treat it as a transport failure on every channel whose response could occupy
that queue. Stop those channels, preserve completion-unknown outcomes and
recover through a new session. A generic backend I/O error is not proof of
overflow unless the backend identifies it or the host can otherwise establish
the lost-report condition.

## Reading results

Process each Input response in this order:

1. validate the HID report and identify its channel;
2. before buffering any fragment on an active channel, check that the channel
   has an outstanding request. If it has none, stop Output on that channel
   immediately and treat the unsolicited Input as a transport failure;
3. validate the frame fields, reassemble the complete message and check that
   it contains the full 10-byte header;
4. compare `seq`, `cmd` and `target`, then validate the status, length, counts
   and data for that command;
5. commit the result to the application; and
6. release the host-side channel only after validation succeeds.

An unexpected report or a failed check is a transport failure, not a command
result.

Use a dedicated reader or event loop while any request is outstanding. A
backend timeout ends only that bounded read call; it does not discard unread
Input or complete an OHBP request. Keep the request outstanding until one of
these happens:

- **A valid response arrives.** Deliver the result. The channel can take its next
  request, after an [INFO check](openhidbus-protocol.md#channel-states) if this
  was a clock or reset command.
- **The channel has a transport failure or the session ends.** Report completion
  unknown. Do not use the channel again until a new session.

**Interpreting bus results.** I²C `OK` means that the device ACKed. It may still
be busy inside, for example with an EEPROM write. SPI `OK` does not show that a
device was there or accepted the data. After an I²C failure, the device may still
hold the bus and may have acted on the request, even if both counts are zero.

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
request is known to be unrelated, the rejected operation did not execute.

`RESOURCE_BUSY` means execution never began. With `BUS_BUSY`, the adapter
tried to acquire the I²C bus but never sent START. In either case, no bus
transaction began. The host may submit a new request with a new `seq`.

After a transfer or clock command returns `BUS_TIMEOUT` or `BUS_ERROR`, read
INFO before sending more work on that channel. The adapter
[may have inhibited it](openhidbus-protocol.md#channel-states). After a NACK or
`ARBITRATION_LOST` the read is optional. NACKs are common when scanning a bus or
waiting for an EEPROM, and an inhibited channel answers the next transfer with
`CONTROLLER_INHIBITED` without running it.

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
3. repeat discovery. Do not send on a channel that changed from state 3 or 1 to
   state 0 before this host sent a clock command; that is evidence that old
   Output ran in the new session. Re-establish a clean session, or leave the
   channel unused, unless the backend proves that no old request or response
   can still execute or arrive. Once the channel is clean, set the intended
   clock even if INFO already reports the same rate.

A matching `session_id` or a higher `seq` does not prove that old traffic is
gone. If the backend can't exclude it, leave the channels unused.

## Sharing and handover

The adapter can't tell programs apart, so only one should own the interface at a
time. A new owner can continue in the current session only if:

- no request from an earlier owner is unanswered or still waiting to be sent;
- no Input from an earlier owner can be mistaken for its own;
- for each channel it will use, it knows the previous request's `seq` or can
  establish that no request has been sent in this session; and
- the channels it uses have had no transport failure.

It then checks each channel's state and clock. If sequence history is unknown,
start a new session and exclude old traffic, or leave that channel unused.
Do not send a trial request to discover the last `seq`: it could execute.
Options, simplest first:

| Method | Suits |
| --- | --- |
| Start a new session and exclude old traffic | Any case, including an unknown earlier owner |
| Keep one process open that serves all clients (a broker) | Several programs, or frequent short commands |
| Clean handover | Programs that run one after another and cooperate |
| Verified takeover | Taking over after a crash when sequence history is known and earlier traffic can be excluded |

**Clean handover.** The earlier owner has received a valid response to every
request, has no Output queued and has had no transport failure. It passes this
information and each channel's sequence history to the new owner through a
trusted handover, for example under a lock held throughout. An empty Input
queue is not enough evidence.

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

Use the narrowest recovery boundary that applies:

1. A synchronized state-1 channel may use channel reset, if safe to try.
2. A channel transport failure requires a new USB session before that channel
   is reused.
3. An adapter-wide failure or failed session recovery may require an
   authorized System Reset or host-driven USB reset.
4. A device that remains unavailable may require manual power reset.

| Problem | What helps |
| --- | --- |
| State 1, `INTERNAL` or `CONTROLLER_INHIBITED` with a synchronized stream | [Channel reset](openhidbus-protocol.md#channel-reset) if safe to try |
| Channel reset returns `RESOURCE_BUSY` | Retry with a new `seq` after a bounded delay; the reset did not run |
| Channel reset returns `CONTROLLER_INHIBITED` | Resolve the unsafe condition before considering another reset |
| Channel reset returns `BUS_TIMEOUT` or `BUS_ERROR` | Leave the channel unused; consider authorized broader recovery if it is needed |
| Channel reset returns `INTERNAL` | Leave the channel inhibited; consider authorized broader recovery if it is needed |
| Transport failure | A new session, for example through a System Reset |
| Adapter doesn't respond or doesn't come back | USB reset, then a manual power reset |
| I²C keeps returning `BUS_BUSY` | A device may be holding the bus. No reset here is guaranteed to free it |

**Example.** An SPI write times out at the host. Even if INFO shows state 1,
leave the channel alone and report completion unknown. An authorized USB
reset can start a new session without rebooting the adapter. If a reboot is
needed instead, use System Reset. In either case, exclude stale traffic,
repeat discovery and set the clock before resuming transfers. Never replay
the write automatically.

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
  one authorized host-driven USB reset if the backend and operating system can
  establish one. Not every user-mode host API can reset a USB device. If the
  API cannot reset it, stop and require an authorized physical disconnect and
  reconnect or power cycle. Do not issue another System Reset write while
  acceptance of the earlier write remains uncertain.

What the reboot write tells the host:

| Result of the write | Next step |
| --- | --- |
| Completes | The reboot was accepted; wait for a new session |
| Stalls | The control request did not complete successfully. Read report `0x02`. `Rebooting` or a disconnect: wait for a new session. `Ready`: no reboot is currently indicated; treat the write as rejected or unconfirmed according to what the backend can establish |
| Times out or fails in another way | Wait for a new session without retrying. If none appears and the backend cannot force a new USB session, stop and require physical disconnect/reconnect or power cycling |

Before using the returned device, establish that it is the intended adapter.
The OHBP signature and protocol version establish compatibility, not identity.
A unique serial string, when present, together with the USB topology or trusted
host configuration can support selection of the intended adapter, but none of
those fields authenticates the device. Security-sensitive operation requires
explicit trusted configuration or user confirmation. If identity is unclear,
ask the user, or stop if the system is unattended.
A new session shows that communication is back, not that the adapter restarted:
an ordinary USB reset starts one too.

## Access and logging

- Limit access to the HID device with operating system permissions or a broker.
  Anyone who can open it can drive the buses and reboot the adapter.
- Do not treat VID/PID, the protocol signature, names or serial strings as
  authentication. Require user selection or trusted configuration before
  accessing a bus, especially when several candidate adapters are present.
- Log protocol errors, channel-state changes, session changes, status codes and
  diagnostic counters, but do not record bus payloads or target addresses by
  default.
