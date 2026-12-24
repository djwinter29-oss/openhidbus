# OHBP host implementation reference

This document is the host-side companion to the
[OpenHIDBus Protocol (OHBP) specification](openhidbus-protocol.md). It
specifies what a host library or application MUST do to use an OHBP
adapter safely: discovery, ownership, configuration, waits and recovery. The protocol specification remains
the authority for every wire layout, numeric assignment, status meaning
and device-observable state transition; if this document appears to
conflict with it, the protocol specification wins and the conflict is a
defect to report. Device obligations are in the
[device implementation reference](openhidbus-device.md).

Requirement levels and encoding follow
[Reading the contract](openhidbus-protocol.md#reading-the-contract).

## Contents

1. [Part 1: Required host behaviour](#part-1-required-host-behaviour)
2. [Part 2: Host conformance](#part-2-host-conformance)

The planned language API mappings are informative and live in the
[host API mapping](../docs/host/api-mapping.md).

## Part 1: Required host behaviour

Part 1 is normative for every OHBP host. A host that does not follow it
can misidentify a device, consume another owner's responses, replay an
operation with unknown completion or accept an old report as a new
result, even when every report it sends is well formed.

### Finding an adapter

#### Identifying an OHBP interface

Before the passive fingerprint matches, a host MUST NOT send reports
to the interface, except for the identity-only read specified below.
A parsed descriptor or OS HID capability record is sufficient only if
it establishes every required property below. The fingerprint is:

1. one top-level Application collection with Usage Page `0xFF4F` and
   usage `0x4842`;
2. Feature report `0x01` with usage `0x04` and 63 data bytes;
3. I²C and SPI channel reports, when present, have the
   [report ID allocation](openhidbus-protocol.md#report-id-allocation): contiguous pairs from
   channel 0 of each family, with Feature
   `0x20 + 2i` with usage `0x05` or `0x40 + 2i` with usage `0x06`, each
   with 63 data bytes, plus Output (usage `0x02`) and Input (usage `0x03`)
   for the paired data ID;
4. one size `R`, the same for Output and Input, for all I²C and SPI data
   reports, within the [report size](openhidbus-protocol.md#report-sizes)
   bounds and no larger than the interrupt endpoints' `wMaxPacketSize`
   where the backend exposes it;
5. no malformed known report pair and no report ID `0x00`.

**Verified interface.** After a fingerprint match, read the
[Device Identity report](openhidbus-protocol.md#device-identity-report-0x01) and
require that `signature` and the channel counts agree with the
fingerprint. For OHBP 0.1, also require that the descriptor contains no
other report IDs and at least one I²C or SPI channel. For a supported
higher minor of major 1 or later,
ignore unknown reports in allocated extension ranges; after selecting a
version, reject only descriptor combinations that contradict that
version's rules. This two-stage check permits a newer compatible minor
to add reports without preventing an older host from reading Feature
`0x01`. Only after these checks pass may the host proceed to channel INFO.

**Identity-only candidate.** If the fingerprint cannot be verified because
descriptor evidence is incomplete (not because it mismatches), an explicitly
selected interface MAY receive only a `GET_REPORT` for Feature `0x01`.
This diagnostic path MUST NOT be used for automatic probing. A valid reply
does not verify the interface: no channel INFO read or write or bus command
is permitted until the verified-interface checks pass.

#### Validating the Device Identity report

Read the report as described in
[Accessing Feature reports](openhidbus-protocol.md#accessing-feature-reports),
then apply these host rules:

* Bound the read with a finite implementation-specific deadline. A failed,
  short or malformed read MUST fail discovery, not return default
  information.
* Always read all 63 data bytes and decode them according to
  `protocol_major` and `protocol_minor`.
* MUST reject a wrong `signature` or length, a count above 16, both counts
  zero, or a name byte outside `0x20..0x7E` before its first NUL or
  nonzero after it.
* MUST reject nonzero reserved bytes when the protocol version is one
  the host implements, and MUST ignore them when it is a higher minor
  version of a released major version (1 or later) the host implements.
* Where the backend exposes the report descriptor, MUST verify every
  report required by the selected profile, including the reports implied
  by the counts and the sizes in the [USB HID binding](openhidbus-protocol.md#usb-hid-binding).
  OHBP 0.1 additionally requires exact report closure; a newer compatible
  minor may declare reports allocated by that minor.
* MUST validate channel INFO before accessing a channel's bus.
* After USB reset, disconnect or reconfiguration, rediscover rather than using
  cached counts.

#### Trust

* Descriptor values and `signature` identify the protocol; they do not
  authenticate a device. Hosts MUST verify that the descriptor, Device
  Identity counts and channel INFO agree.
* Hosts SHOULD require user selection or trusted configuration before bus
  access and MUST NOT identify OHBP devices by VID/PID alone.
* Implementers must use USB identifiers they are entitled to use.
* Before channel discovery, establish all required report sizes and
  ownership. If the backend cannot do so or cannot deliver the required
  reports, fail locally rather than guessing sizes or silently changing
  transfer paths.

#### Addressing a bus

The host route to a bus is **(physical adapter, report ID)**. The I²C
target address or SPI chip select then selects the peripheral on that bus.

1. Enumerate candidate HID interfaces and keep only those matching the
   [fingerprint](#identifying-an-ohbp-interface).
2. Read and validate the [Device Identity report](openhidbus-protocol.md#device-identity-report-0x01),
   its protocol version and channel counts, and the report sizes declared
   by the [report descriptor](openhidbus-protocol.md#report-descriptor).
3. Establish ownership of the channel and read its
   [I²C INFO](openhidbus-protocol.md#i²c-info-capabilities) or [SPI INFO](openhidbus-protocol.md#spi-info-capabilities)
   Feature report, then follow the
   [channel reset procedure](#channel-reset-procedure).
4. Use the paired data report ID for the request and its reply. Verify
   the [I²C clock](openhidbus-protocol.md#i²c-channel-configuration) or
   [SPI clock](openhidbus-protocol.md#spi-channel-configuration). Put the I²C target address in
   `address`, or the SPI select index in `cs`. Neither is a
   channel number.

See the [wire examples](../docs/wire-examples.md) for concrete bus operations.

### Using a channel

Three distinctions govern every channel rule in this document:

* An INFO read is a snapshot, not an ordering barrier.
* A reset returns the channel to Idle but does not check whether the
  physical bus is idle or undo earlier bus effects.
* A transfer or exchange that times out or loses its response may have
  reached the target. Never replay it automatically.

#### Ordinary flow

The host serializes operations on a channel; separate channels are
independent. For I²C channel `i` the Feature report is `0x20 + 2i`; for
SPI channel `i` it is `0x40 + 2i`.

1. Read the [Device Identity report](openhidbus-protocol.md#device-identity-report-0x01) and
   check that `i` is below `i2c_count` or `spi_count`.
2. Read the channel's INFO and [validate](#validating-info) it: for I²C
   the clock and topology, for SPI the modes, bit order, selects and their
   polarity. Note `reset_epoch`.
3. Reset the channel and follow the
   [channel reset procedure](#channel-reset-procedure) until it confirms
   the new `reset_epoch` with `controller_state` 0.
4. If needed, write `clock_khz` and read it back, following
   [host clock configuration](#host-clock-configuration).
5. Submit one I2C_TRANSFER or SPI_EXCHANGE and wait for its complete
   response before the next command on this channel.

If anything goes wrong (a timeout, a lost or invalid response, or
inhibition), reset the channel and continue from step 4. Some conditions
cannot be detected or fixed by the host; see
[recovery limits](#recovery-limits).

#### Validating a response

Only one request is outstanding per channel, so the host knows the
command from the matching `id`.

**Stale reports.** Hosts MUST silently discard an Input report for the
channel whose `id` is not that of the outstanding request, or that
arrives when no request is outstanding. Such a report answers an earlier
request superseded by a [channel reset](#channel-reset-procedure) or a
previous owner; the device may still deliver it after the reset. It is
not an invalid reply, and a host MAY count it for diagnostics.

Hosts MUST treat as an **invalid reply** an Input report with the
outstanding `id`:

* whose length is not `R`;
* whose other [echoed fields](openhidbus-protocol.md#data-reports)
  differ from the outstanding request;
* with an unassigned status, or a status the family never returns;
* with counts or a body impossible for that command and status, for
  example nonzero counts on a pre-execution error, progress above the
  request, `0xffff` for a count the operation does not use, an OK with
  counts other than the request's, received bytes on an I²C write, any body on an error status or
  on an SPI exchange without RX, or an SPI OK with RX set whose body is
  not exactly `count` bytes;
* with nonzero padding.

An invalid reply is [completion unknown](#unknown-completion-and-recovery)
for the outstanding request. Under
[single ownership](#ownership-and-concurrency) with no pending recovery,
a matching response answers the sole outstanding request; a matching `id`
alone cannot prove which request executed if IDs collide.

#### Validating INFO

Read INFO with a finite deadline. Before any
channel command, validate the descriptor, the length, every field, every
reserved byte and bit, and every reserved value. Each family lists its
field checks: [I²C](openhidbus-protocol.md#i²c-info-capabilities) and
[SPI](openhidbus-protocol.md#spi-info-capabilities). Fail discovery on any mismatch or failed
read. Newer minors follow the [INFO extension policy](openhidbus-protocol.md#info-extension-policy).

Hosts SHOULD cache validated capabilities for the open channel session
rather than reading them before every transfer; the clock, state,
`reset_epoch`, `line_state` and the diagnostic counters are live. Hosts MUST show the I²C
`topology` to users, for example in device information, and SHOULD show
it before the first transfer on a general-purpose adapter.

#### Reading diagnostics

The [channel diagnostics](openhidbus-protocol.md#channel-diagnostics)
are for monitoring and troubleshooting, never for control decisions.

* Report activity as the difference between two readings, computed
  modulo 2^32. A delta is exact only if the counter advanced by strictly
  fewer than 2^32 between the readings; the host establishes that from a
  rate bound for each kind of counter, and treats the delta as unknown
  when the gap exceeds the bound or no bound is available:
  * **Byte counters** (`bytes_out`, `bytes_in`) advance by at most the
    bytes clocked. Using the highest clock committed at any time in the
    interval, 2^32 bytes take at least `2^35 / actual_hz` seconds on SPI
    (under nine minutes at 65.535 MHz) and about
    `9 * 2^32 / (1000 * clock_khz)` seconds on I²C.
  * **Report counters** (`transactions`, `faults`, `rejected`,
    `discarded`) advance at most once per Output report, independent of
    the bus clock. Each report is one packet on the interrupt OUT
    endpoint, so the endpoint descriptors bound their rate: the packets
    per service interval given by `bInterval` and, at high speed, the
    additional-transaction bits of `wMaxPacketSize`. With `bInterval` 1,
    full speed allows at most 1000 reports per second (2^32 takes over
    49 days) and high speed at most 24,000 (over 49 hours).
  * **`resets`** advances at most once per accepted reset write, and no
    portable bound limits how fast another client can issue control
    requests. Treat a `resets` delta as unknown unless the host knows
    every reset write in the interval, for example as the exclusive
    owner; `reset_epoch` remains the only recovery signal.

  A USB reset or reconnect restarts every counter at zero; take a new
  baseline then, as part of
  [after a USB reset or disconnect](#after-a-usb-reset-or-disconnect).
* For exact accounting of your own requests, read INFO only while no
  request of yours is outstanding on that channel. The counters still
  include every other client's traffic.
* A growing `discarded` count usually means wrong Output report lengths,
  zero IDs, writes during a reset or a second client writing while a
  request is active; a growing `rejected` count means host validation
  errors, ID reuse or busy I²C buses.
* `discarded`, and counts for INTERNAL or reset-aborted requests, are
  [best-effort](openhidbus-protocol.md#channel-diagnostics): treat them
  as lower bounds and never report a shortfall as a device failure.
* Do not poll INFO just for counters more often than the
  [Feature poll pacing](#host-waits) allows.

#### Caching controller state

* Hosts MUST NOT let a late read replace a newer verified clock or state.
  Discard unordered snapshots for cache updates.
* A command result takes precedence over an earlier snapshot:
  CONTROLLER_INHIBITED and INTERNAL each establish state 1, because the
  device publishes inhibition before sending INTERNAL; INTERNAL also
  leaves the operation's completion unknown.
* While state is 1 or 2 or readiness is unknown, withhold normal commands
  and obtain a fresh operational snapshot before resuming.
* State 0 is not a guarantee about a later command and never ends
  recovery on its own; recovery needs a read showing that a channel reset
  completed, by a changed `reset_epoch`, with state 0.

### Ownership and transaction IDs

#### Ownership and concurrency

**One owner per channel.** Each bus channel has one host owner and at most
one outstanding request. Hosts MUST serialize requests through the
response on that channel.

* All channels share one HID interface, so an exclusive OS open claims the
  whole adapter and cannot isolate one channel.
* **Portable baseline.** Exactly one process opens the adapter and owns
  all its channels. It demultiplexes Input reports by report ID and MAY
  assign each channel to one client through its own API, for example as
  a broker. Hosts that cannot obtain this arrangement MUST fail locally.
* **Shared handles (not portable).** Several processes MAY open the
  adapter only if the backend delivers every Input report to every handle
  and the holders coordinate channel ownership. This is outside the
  portable baseline and must be demonstrated per backend.
* Each handle that receives Input reports has its own bounded queue, and
  a backend may drop reports when it is full. Every holder MUST keep
  reading its handle while it is open and discard reports for channels it
  does not own. A response lost to overflow is
  [completion unknown](#unknown-completion-and-recovery).
* If ownership cannot be established, fail locally. Concurrent
  uncoordinated use of one channel is unsupported.

#### Choosing transaction IDs

* At the start of each host session on a channel, for example after
  acquiring ownership, choose an unpredictable nonzero initial ID, for
  example from a random source. Then increment for each new request,
  wrapping `65535` to 1. The sequence continues across
  [channel resets](openhidbus-protocol.md#channel-reset) for every family.

**Handoff.** A new owner does not know the previous owner's IDs. Its
first [channel reset](openhidbus-protocol.md#channel-reset) stops the
previous owner's work; the [stale-report rule](#validating-a-response)
and an unpredictable initial ID keep any of its reports that are still
delivered from matching a new request.

#### Detecting a second client

The device silently discards an Output report that arrives while another
request on the channel is active. A host whose request is discarded this
way sees only a timeout, which is
[completion unknown](#unknown-completion-and-recovery). Repeated timeouts
together with a growing `discarded` count suggest that
[single ownership](#ownership-and-concurrency) is violated; the host MUST
NOT retry automatically and SHOULD report a possible ownership error.

### Configuring a channel

#### Feature write ordering

Before using INFO as a read-back or reset baseline, the host MUST ensure
that every earlier Feature write for the channel has completed or cannot
still reach the device or commit. A timed-out or cancelled write is not
proof that it was rejected. This rule also applies at ownership handoff:
an exclusive open alone does not establish Feature write ordering.
If the backend cannot establish ordering within a finite deadline, the
host MUST invalidate its cached configuration and keep the channel out
of use. A read on its own is not proof of ordering.

#### Host clock configuration

The exclusive owner MUST hold the channel reservation from checking the
clock through validation of the dependent operation's result. Write the
clock only after a completed channel reset and with no command outstanding.
All target handles on the channel MUST share one verified clock cache.
If a write is needed, read back INFO after applying
[Feature write ordering](#feature-write-ordering), including after a
stall or timeout. Treat the verified snapshot as authoritative. Do not
submit the operation unless the channel is operational and the read-back
confirms the requested clock setting and, for SPI, an acceptable actual
rate. A stall does not identify the reason a write was rejected.

### Waits, completion and recovery

#### Host waits

* USB delivery and host scheduling are extra. Hosts SHOULD allow
  documented margin and MUST bound waits.
* Feature reads and writes use a finite host deadline of at least the
  device's 50 ms [Feature request bound](openhidbus-protocol.md#accessing-feature-reports)
  plus documented host and backend margin; it does not depend on INFO.
* For commands, budget request delivery, `operation_ms` and response
  delivery separately.
* **Pacing Feature polls.** When polling INFO, for example while waiting
  for a reset, hosts SHOULD wait at least 1 ms after one control request
  completes before starting the next, so that one client does not
  monopolize the shared control endpoint.

#### Unknown completion and recovery

**Completion unknown.** Timeout, disconnect, reset or an invalid reply
after submission means **completion unknown** unless a definitive result
was received.

* USB cancellation does not undo a bus action.
* Surface completion unknown separately from a reported bus timeout.
* A valid final error completes the exchange; it does not necessarily
  establish the peripheral's state.

**Recovery.** After uncertain completion or an unclean ownership handoff,
quarantine the affected channel. Closing a handle, waiting, changing ID or
sending INFO is **not** a recovery barrier.

* Use a [channel reset](openhidbus-protocol.md#channel-reset), within the bounds of the
  [recovery limits](#recovery-limits). When those are exhausted, report
  the condition and stop.
* A USB device reset or reconnect is never automatic and is not a
  recovery step of this protocol. A user MAY take it explicitly after the
  host has reported and stopped, for example when the control endpoint no
  longer answers. It affects **all** channels: coordinate with their
  owners first, cancel and drain old host I/O, and treat unresolved
  operations on every affected channel as unknown.

#### After a USB reset or disconnect

* Reacquire ownership, verify identity, read a fresh Device Identity
  report and channel INFO, and invalidate all old configuration before
  further transfers.
* This barrier does not undo peripheral effects or authorize replay.

### Channel reset procedure

**When to reset.** The host MUST reset the channel:

* after acquiring ownership, before its first clock write or command. An
  exclusive open does not prove that a previous owner left the channel
  idle;
* after completion unknown: a timeout, or a lost or invalid response;
* to clear inhibition (`controller_state` 1).

A continuing session needs no reset between transfers.

**Procedure.** The wire request and the device obligations are defined in
[Channel reset](openhidbus-protocol.md#channel-reset). Only the channel
owner writes resets, and a host MUST make at most 8 reset writes per
recovery, including retries. Each attempt starts from a settled baseline
and expects exactly one epoch increment, including `255` to `0`. A USB
reset invalidates the baseline: rediscover rather than comparing epochs
across USB sessions.

1. Hold exclusive ownership of the channel. Stop submitting, then cancel
   and join every Output write for the channel so that none can reach the
   device after the reset. Settle all earlier channel Feature writes,
   including during ownership handoff, as required by
   [Feature write ordering](#feature-write-ordering).
2. With a finite deadline, wait for any previous reset to finish. Read
   a fresh INFO snapshot with `controller_state` 0 or 1 and note its
   `reset_epoch` as `E`. This is the settled baseline for one attempt.
3. Submit one reset write and require positive acceptance (successful
   USB control completion). An epoch change alone cannot acknowledge
   a stalled or timed-out write. A host MAY retry `reset` 1 after a stall
   or timeout within the limit of 8 writes, but only by returning to
   step 1 and taking a new baseline. Never resend a `reset` 2; see
   [bus clear](#requesting-an-i²c-bus-clear).
4. Keep reading Input reports throughout, so that sibling results are
   delivered; for this channel no request is outstanding, so every report
   is stale and discarded.
5. After positive acceptance, poll INFO within `operation_ms` plus a
   host margin. Require `reset_epoch == (E + 1) mod 256` and state 0
   before resuming. State 1 at that epoch proves reset
   completion but not readiness; after `reset` 1 the host MAY make one
   further recovery attempt, starting again at step 1. Otherwise report
   inhibition and stop. On timeout, unexpected epoch or USB session
   change, do not resume using this baseline.
6. Send the next command with the next ID of the channel's host sequence.
   The host MUST continue its sequence across resets and MUST NOT restart
   it, for example at 1.

Expected host decisions (`SET_REPORT` writes to the channel INFO report):

| Control and INFO sequence | Host decision |
| --- | --- |
| Prior owner's reset still pending, then INFO moves from state 2 at epoch 7 to state 0 at epoch 8 | Use epoch 8 as the baseline only after earlier writes are settled; still submit and confirm a new reset |
| Baseline 8; `SET_REPORT` stalls or times out; INFO shows state 0 at epoch 9 | Do not resume from this observation; a permitted ordinary retry requires settling and a new baseline |
| Two device-side reset writes join while state 2 at epoch 8 | Publish one completion at epoch 9; a host following the steps above does not deliberately overlap reset writes |
| Baseline 255; accepted `SET_REPORT`; same USB session shows state 0 at epoch 0 | Resume with the next ID; discard any late Input report with an older `id` |
| `SET_REPORT` carrying `reset` 2 loses its completion; INFO later shows both lines high | Report unknown clear outcome; do not resend or use the line sample as a recovery barrier |

An old Input report can still arrive after the new epoch, from the
device's IN endpoint or an OS buffer. It carries an `id` from before the
reset, which cannot equal the next request's `id` until the sequence has
advanced through all 65535 IDs, so the stale-report rule discards it.
This is why the host MUST continue its ID sequence. Each backend must
still demonstrate that a newly opened handle receives no Input report
queued before it was opened, so that a new owner's random initial ID is
the only exposure to a previous owner's reports.

For example, after losing the response to ID 5 on I²C 0, settle earlier
writes and read the baseline from Feature `20` (epoch 3). After the reset
write completes successfully, keep discarding Input `0x21` while polling
for epoch 4 and state 0. The next transfer uses ID 6; a late response
with ID 5 is discarded as stale. I²C 1 and the SPI channels continue without rediscovery.

### Requesting an I²C bus clear

A [bus clear](openhidbus-device.md#bus-clearing) is an electrical recovery that can disturb
targets. Request it (`reset` 2) only by explicit user action, never
automatically, as a retry or on a shared bus, and only when the channel
advertises feature bit 4 with `topology` 1. One explicit user
authorization permits **at most one** `reset` 2 write. On uncertain
delivery, keep the channel quarantined and report the clear outcome as
unknown; INFO may be read for diagnostics, but never resend the clear.
Treat interrupted target operations as having unknown effects. Board firmware MAY also provide recovery
outside OHBP, but an OHBP transfer, clock write or `reset` 1 MUST NOT
trigger it.

**Reporting the outcome.** INFO cannot say whether a clear pulsed, sent
STOP or freed the bus: the device may skip electrical recovery when it
cannot prove the controller quiescent, and `line_state` is a live sample
taken when INFO is read, not a record of the clear. Report these as
separate facts:

1. **Controller reset**: completed when the epoch reached
   `(E + 1) mod 256`; then state 0 (operational) or 1 (inhibited).
2. **Current line levels**: the `line_state` of a fresh snapshot, or
   "not sampled" when bit 7 is clear. Both lines high at that instant
   suggest, but do not prove, that the next transfer can acquire the
   bus.
3. **Clear outcome**: always "not confirmed" in this profile. Never
   report that the clear succeeded, failed or ran, and never use a line
   sample as a recovery barrier or as permission to retry.

**Interpreting `line_state` generally.** A fresh sample helps diagnose
the present condition but cannot explain an earlier BUS_BUSY with
certainty: the lines may have changed between the failure and the read,
and other masters or targets can move them at any time. Present it as
"lines sampled now", together with the time of the read.

### Recovery limits

OHBP does not promise that a host can recover every bus failure. It
promises that every failure is detected where the bus allows it and
reported honestly: each request ends in a definitive result or
*completion unknown*, and the channel's condition is visible in INFO.

* Recovery is bounded to a [channel reset](openhidbus-protocol.md#channel-reset), one further
  reset after an inhibited result and, on I²C, an explicitly requested
  [bus clear](openhidbus-device.md#bus-clearing).
* A host MAY retry a BUS_BUSY result, which proves that no START was
  sent, only a bounded, configurable number of times within the caller's
  deadline; then it reports the bus as held.
* A USB device reset or reconnect is never automatic; see
  [unknown completion](#unknown-completion-and-recovery).
* Beyond that the host reports the condition and stops; the remedy is
  outside OHBP, for example power cycling the target or fixing the
  wiring.

**I²C.**

| Condition | What INFO and results show | Host action |
| --- | --- | --- |
| Effects of an aborted or lost transfer | Completion unknown; a reset never reveals them | Reset; never replay automatically; report the operation as unknown |
| Controller cleanup keeps failing | `controller_state` 1 after two resets | Report the channel inhibited and stop |
| SDA held low by a target | BUS_BUSY; a fresh `line_state` sample may show `82` | Report; a bus clear only by user action, single master only |
| SDA still low after a bus clear | A fresh `line_state` sample shows `82` after the reset completed | Report the reset completed, the lines sampled now and the clear outcome as not confirmed; stop |
| SCL held low | BUS_BUSY; a fresh `line_state` sample may show `81` or `80`; a bus clear does not clock | Report the bus as stuck and stop |
| Shared bus without monitoring | `topology` 0 without feature bit 3; UNSUPPORTED if a request is sent | Refuse access locally; never retry |
| Another master holds the bus | BUS_BUSY or ARBITRATION_LOST | Report; retry only BUS_BUSY, within the bound above; never retry ARBITRATION_LOST automatically |
| Line levels not readable | `line_state` bit 7 clear | Report results without line diagnosis |

**SPI.**

| Condition | What INFO and results show | Host action |
| --- | --- | --- |
| Effects of an aborted or lost exchange | Completion unknown; the reset ends the select but never reveals how far the target got | Reset; never replay automatically; report the operation as unknown. Target-specific resynchronization, such as a flash reset command, is an application decision |
| Controller cleanup keeps failing | `controller_state` 1 after two resets | Report the channel inhibited and stop |
| Target absent, not driving its output, wired for another mode, or clocked too fast for the wiring | OK with wrong or constant data; SPI has no acknowledgement | Not detectable by OHBP; the application validates data, for example by reading an identification register |
| A select or clock line driven by other hardware | Nothing; SPI INFO has no line diagnostics | Not detectable; this profile assumes the adapter is the only SPI master |

A host library MUST surface every **observable** failure condition above
as a distinct error, not as a generic timeout. Conditions that the protocol cannot observe
(such as an absent SPI target on an electrically successful exchange)
preserve OK and the received bytes; target identification and data
plausibility belong to the application.

## Part 2: Host conformance

Host vectors use the naming rule in
[Conformance coverage](openhidbus-protocol.md#conformance-coverage) and run against fakes of
the device and HID backend; hardware runs are separate evidence.

| Prefix | Rule source | Minimum coverage |
| --- | --- | --- |
| `HOST-ID` | [Identifying an OHBP interface](#identifying-an-ohbp-interface), [validating the Device Identity report](#validating-the-device-identity-report) | Fingerprint match and each mismatch; every Device Identity rejection, including a count of 17 while 16 is accepted; incomplete evidence permits only a manual identity read, never channel INFO |
| `HOST-INFO` | [Validating INFO](#validating-info), [caching controller state](#caching-controller-state) | One rejection per family field check; a late snapshot does not replace a newer verified state |
| `HOST-DIAG` | [Reading diagnostics](#reading-diagnostics) | Deltas correct across a 32-bit wrap; a byte-counter gap beyond the clock bound and a report-counter gap beyond the endpoint rate bound each reported as unknown; a `resets` delta reported as unknown when other clients may reset; a new baseline after a USB reset; counters never used for control decisions |
| `HOST-RESP` | [Validating a response](#validating-a-response) | One invalid-reply case per listed condition, each surfaced as completion unknown; a valid response of every status accepted |
| `HOST-CTRL` | [Feature write ordering](#feature-write-ordering), [host clock configuration](#host-clock-configuration) | A delayed clock write cannot be bypassed by read-back after timeout; settled and unsettled outcomes; two targets needing different settings on one channel; sibling results unaffected |
| `HOST-RST` | [Channel reset procedure](#channel-reset-procedure) | Every row of the expected host decisions table; epoch wrap; lost control completion; a late old Input report discarded as stale after the new epoch; continued ID sequence; at most eight writes per recovery; INFO polls paced as in host waits |
| `HOST-CLR` | [Requesting an I²C bus clear](#requesting-an-i²c-bus-clear) | One write per authorization; lost completion reported as unknown without resend; the three outcome facts reported separately |
| `HOST-OWN` | [Ownership and transaction IDs](#ownership-and-transaction-ids) | Stale `id` discarded without being treated as an invalid reply; wrong echoed fields with a matching `id` treated as invalid; handle-queue overflow treated as completion unknown |
| `HOST-REC` | [Recovery limits](#recovery-limits) | Each observable condition surfaced as a distinct error; bounded BUS_BUSY retry; no automatic USB reset |

All bindings MUST implement the same wire semantics and pass shared golden
vectors. Separately, the Python shim must be tested with unchanged upstream
imports, constructors, supported call signatures, return values, exceptions,
and recorded bus traces. C# adapters must be tested against the documented
`System.Device` behavior and transaction traces. Passing protocol vectors
alone does not establish source or behavioral compatibility.

Before any compatibility release, pin the `smbus2`, `spidev` and
`System.Device` package/API baselines, publish the complete supported-call
matrix, and test at least representative unchanged applications. Unknown
calls or behaviour outside that matrix are not covered by a
drop-in-compatibility claim.
