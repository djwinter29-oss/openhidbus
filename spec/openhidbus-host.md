# OHBP host implementation reference

> Historical companion for the pre-v1 design. This document is not a
> requirement source for released OHBP v1; use the v1 protocol and host
> references under `docs/reference/`.

This document is the host-side companion to the
[OpenHIDBus Protocol (OHBP) specification](../docs/reference/openhidbus-protocol.md). It
specifies what a host library or application MUST do to use an OHBP
adapter safely: discovery, ownership, configuration, waits and recovery.
The protocol specification remains the authority for every wire layout, numeric assignment, status meaning
and device-observable state transition; if this document appears to
conflict with it, the protocol specification wins and the conflict is a
defect to report. Device obligations are in the
[device implementation reference](openhidbus-device.md).

Requirement levels and encoding follow
[Reading the contract](../docs/reference/openhidbus-protocol.md).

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
   [report ID allocation](../docs/reference/openhidbus-protocol.md): contiguous pairs from
   channel 0 of each family, with Feature
   `0x20 + 2i` with usage `0x05` or `0x40 + 2i` with usage `0x06`, each
   with 63 data bytes, plus Output (usage `0x02`) and Input (usage `0x03`)
   for the paired data ID;
4. one size `R`, the same for Output and Input, for all I²C and SPI data
   reports, within the [report size](../docs/reference/openhidbus-protocol.md)
   bounds;
5. no malformed known report pair and no report ID `0x00`.

**Verified interface.** After a fingerprint match, read the
[Device Identity report](../docs/reference/openhidbus-protocol.md) and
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
[Accessing Feature reports](../docs/reference/openhidbus-protocol.md),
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
  by the counts and the sizes in the [USB HID binding](../docs/reference/openhidbus-protocol.md).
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
* Use only backends shown to have the
  [required properties](../docs/reference/openhidbus-protocol.md) for the
  advertised sizes.
* An API may require a buffer longer than the report. Set the unused
  Output bytes to zero: they may reach the device, which ignores them only
  if they are zero. For Input, use the report ID and the descriptor's
  `R_i`, never the API's returned length, to find the end of the report.

#### Addressing a bus

The host route to a bus is **(physical adapter, report ID)**. The I²C
target address or SPI chip select then selects the peripheral on that bus.

1. Enumerate candidate HID interfaces and keep only those matching the
   [fingerprint](#identifying-an-ohbp-interface).
2. Read and validate the
   [Device Identity report](../docs/reference/openhidbus-protocol.md),
   its protocol version and channel counts, and the report sizes declared
   by the [report descriptor](../docs/reference/openhidbus-protocol.md).
3. Establish ownership of the channel and read its
   [I²C INFO](../docs/reference/openhidbus-protocol.md) or
   [SPI INFO](../docs/reference/openhidbus-protocol.md) Feature
   report, then follow the
   [channel reset procedure](#channel-reset-procedure).
4. Use the paired data report ID for the request and its reply. Verify
   the [I²C clock](../docs/reference/openhidbus-protocol.md) or
   [SPI clock](../docs/reference/openhidbus-protocol.md). Put the I²C target address in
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

Libraries and applications MUST reject an operation the channel cannot
perform exactly as requested, with an explicit error, rather than change
its bus effects, for example by splitting it, truncating it or emulating
an unsupported mode.

#### Building requests

* Host APIs differ in whether a report buffer includes the report ID.
  Normalize it exactly once, so the device receives the ID once.
* Build every [channel Feature write](../docs/reference/openhidbus-protocol.md)
  from zero with only its one field set. Never modify a report read
  earlier, whose read-only fields are nonzero.
* Request an [address probe](../docs/reference/openhidbus-protocol.md) only on
  explicit caller intent, never during discovery or as a fallback: even
  an address phase can have side effects.

#### Ordinary flow

The host serializes operations on a channel; separate channels are
independent. For I²C channel `i` the Feature report is `0x20 + 2i`; for
SPI channel `i` it is `0x40 + 2i`.

1. Read the [Device Identity report](../docs/reference/openhidbus-protocol.md) and
   check that `i` is below `i2c_count` or `spi_count`.
2. Read the channel's INFO and [validate](#validating-info) it: for I²C
   the clock and topology, for SPI the modes, bit order, selects and their
   polarity. Note `reset_epoch`.
3. Reset the channel and follow the
   [channel reset procedure](#channel-reset-procedure) until it confirms
   the new `reset_epoch` with `controller_state` 0.
4. If needed, write the clock and read it back, following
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

**Input assembly.** The host backend MUST provide complete 64-byte HID
reports. The host routes each report by ID, validates its frame and
reassembles a complete message before correlation as specified in
[response correlation](../docs/reference/openhidbus-protocol.md). It MUST NOT
infer a channel from a USB packet or treat API-only buffer bytes as OHBP
data. It MUST NOT fill in missing report bytes. Invalid framing, including
nonzero frame padding, follows the protocol's host-recovery rule.

**Stale messages.** Hosts MUST discard a complete Input message for the
channel whose `id` is not that of the outstanding request, or that
arrives when no request is outstanding. A message with an older `epoch`
is a normal leftover of a [channel reset](#channel-reset-procedure), not
an invalid reply. Identify stale messages before comparing their body,
echoed fields or counts against the outstanding request. Hosts MUST count
stale messages per channel. A stale message carrying the current epoch
cannot answer any of this owner's requests, so the host MUST report it as
a possible ownership or device fault; the outstanding request keeps
waiting for its own response.

Hosts MUST treat as an **invalid reply** an Input message with the
outstanding `id`:

* whose logical length does not match the status, counts and command;
* whose other [echoed fields](../docs/reference/openhidbus-protocol.md)
  differ from the outstanding request;
* with an unassigned status, or a status the family never returns;
* with counts or a body impossible for that command and status, for
  example nonzero counts on a pre-execution error, progress above the
  request, `0xffff` for a count the operation does not use, an OK with
  counts other than the request's, received bytes on an I²C write or
  any body on an error status;
* for SPI, an OK with RX set, read-only or full duplex, whose body is
  not exactly `count` received bytes, or an OK without RX with any body.

An invalid reply is [completion unknown](#unknown-completion-and-recovery)
for the outstanding request.

#### Validating INFO

Read INFO with a finite deadline. Before any
channel command, validate the descriptor, the length, every field, every
reserved byte and bit, and every reserved value against the constraints
of [I²C INFO](../docs/reference/openhidbus-protocol.md),
[SPI INFO](../docs/reference/openhidbus-protocol.md) and the
[shared discovery rules](../docs/reference/openhidbus-protocol.md).
Fail discovery on any violation or failed read. Compare INFO `report_size`
numerically with the descriptor-derived `R_i`; missing or differing
evidence is fatal for that channel. Because the Input endpoint is shared,
reject the interface if the backend cannot receive and demultiplex every
advertised Input size. Newer minors follow the
[layout extension policy](../docs/reference/openhidbus-protocol.md).
Complete this descriptor/INFO validation before the first clock write,
channel reset or data request. A mismatched `report_size` is not deferred
until a later transaction.

Hosts SHOULD cache validated capabilities for the open channel session
rather than reading them before every transfer; the clock, state,
`reset_epoch` and the diagnostic counters are live. Hosts MUST show the I²C
`topology` to users, for example in device information, and SHOULD show
it before the first transfer on a general-purpose adapter.

#### Reading diagnostics

The [channel diagnostics](../docs/reference/openhidbus-protocol.md)
are for monitoring and troubleshooting, never for control decisions.

* Report activity as the difference between two readings, modulo 2^32.
  `transactions` and `faults` advance at most once per Output report;
  at the full-speed limit of 1000 reports per second they wrap in over
  49 days.
* `transactions` and `faults` are lower bounds that include every
  client's traffic; never report a shortfall as a device failure.
* Take a new baseline after a USB reset or reconnect, which restarts
  every counter at zero.
* Do not poll INFO just for counters more often than the
  [Feature poll pacing](#host-waits) allows.

#### Caching controller state

* Hosts MUST NOT let a late read replace a newer verified clock or state.
  Discard unordered snapshots for cache updates.
* A command result takes precedence over an earlier snapshot:
  CONTROLLER_INHIBITED and INTERNAL each establish state 1, because the
  device publishes inhibition before sending INTERNAL; INTERNAL also
  leaves the operation's completion unknown. Record it, do not replay,
  and reset before another request; use the new epoch and `seq` 1.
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
* All writers MUST coordinate the shared OUT endpoint. When any report on
  the interface exceeds 64 bytes, the
  [abandoned Output](../docs/reference/openhidbus-protocol.md) rules apply:
  one Output submission in flight at a time, and
  [shared OUT recovery](#shared-out-recovery) after acquiring the
  interface and after any submission not confirmed as completely sent.
* A discovery-only host or a baseline host that has no usable Output
  channel sends no flush. It MUST execute the sequence before its first
  Output. The interface owner, not a channel sub-client, performs the
  interface-wide initial reset and flush in a brokered design.

#### Choosing transaction IDs

Build each `id` from the
[transaction ID rules](../docs/reference/openhidbus-protocol.md):

* `seq` 0 is reserved for the
  [flush](../docs/reference/openhidbus-protocol.md) and never identifies a
  request.
* Set `epoch` to the four-byte `reset_epoch` confirmed in step 5 of the
  [channel reset procedure](#channel-reset-procedure). Every session
  starts with that procedure, so a request never carries an epoch the
  host has not confirmed.
* Set `seq` to 1 for the first request after each confirmed reset, then
  increment it for each new request, wrapping 255 to 1. `seq` is never
  zero, and consecutive requests never share an `id`. Encode the
  resulting five-byte `id` as one-byte `seq` followed by little-endian
  32-bit `epoch`.

A lost or uncertain response, and an ownership handoff, are followed by
a reset that changes the epoch, so a new owner need not know earlier IDs.
On DUPLICATE, report that the duplicate submission did not execute; an
earlier result belongs only to its original logical request. Follow the
[ID action table](../docs/reference/openhidbus-protocol.md) before reuse.

#### Detecting a second client

The device silently discards an Output report that arrives while another
request on the channel is active. A host whose request is discarded this
way sees only a timeout, which is
[completion unknown](#unknown-completion-and-recovery). Repeated timeouts
on a channel that the host believes it owns suggest that
[single ownership](#ownership-and-concurrency) is violated; the host MUST
NOT retry automatically and SHOULD report a possible ownership error.

**STALE_EPOCH.** An owner never resets its channel without confirming
the new epoch, so STALE_EPOCH means another client reset the channel or
the host sent a request before confirming a reset. The request did not
execute. The host MUST report a possible ownership error, MUST NOT
resubmit automatically and MUST complete the
[channel reset procedure](#channel-reset-procedure) before any further
request.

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
Host control requests to the same channel MUST be issued in an order that
allows the backend to cancel or join a preceding request before a later
request is submitted. A canceled or timed-out clock write MUST remain
unknown until it is settled and a later ordered control request establishes
its outcome.
The host MUST NOT infer rejection merely because INFO still shows the old
clock, and MUST NOT submit a dependent operation before that outcome or
a channel reset is established after settling the earlier write. An interrupted Feature write MUST NOT be
allowed by the host to commit asynchronously after a later request.

#### Host clock configuration

The exclusive owner MUST hold the channel reservation from checking the
clock through validation of the dependent operation's result. Write the
clock only after a completed channel reset and with no command outstanding.
All target handles on the channel MUST share one verified clock cache.
If a write is needed, read back INFO after applying
[Feature write ordering](#feature-write-ordering), including after a
stall or timeout. Treat the verified snapshot as authoritative. Do not
submit the operation unless the channel is operational and the read-back
confirms the requested I²C clock, or for SPI a `clock_hz` not above the
ceiling that the application accepts. A stall does not identify the reason a write was rejected.

### Waits, completion and recovery

#### Host waits

* USB delivery and host scheduling are extra. Hosts SHOULD allow
  documented margin and MUST bound waits.
* Feature reads and writes use a finite, documented host deadline that
  is independent of INFO and no shorter than the USB 2.0 §9.2.6.4 limits
  the [device should meet](../docs/reference/openhidbus-protocol.md),
  plus backend margin.
* For commands, budget request delivery, `operation_ms` and response
  delivery separately. Derive delivery margins from the endpoint
  descriptors and the measured backend, never from an assumed polling
  interval.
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

* If the Output submission itself was not confirmed as completely sent,
  follow [shared OUT recovery](#shared-out-recovery), which includes the
  channel reset.
* Otherwise use a
  [channel reset](../docs/reference/openhidbus-protocol.md), within the bounds of the
  [recovery limits](#recovery-limits). When those are exhausted, report
  the condition and stop.
* A USB device reset or reconnect is never automatic and is not a
  recovery step of this protocol. A user MAY take it explicitly after the
  host has reported and stopped, for example when the control endpoint no
  longer answers. It affects **all** channels: coordinate with their
  owners first, cancel and drain old host I/O, and treat unresolved
  operations on every affected channel as unknown.

#### Shared OUT recovery

This is how a host carries out the
[abandoned Output](../docs/reference/openhidbus-protocol.md) sequence. It
applies only when a report on the interface exceeds 64 bytes.

1. Stop new Output submissions on every channel; sibling channels keep
   executing and their Input is still read. Cancel and join outstanding
   Output, so that no old submission can reach the device later.
2. Run steps 1 to 5 of the
   [channel reset procedure](#channel-reset-procedure) for the affected
   channel, or for every channel after acquiring the interface.
3. Submit one flush and wait, within a finite deadline, for the backend
   to confirm that it was completely sent. No response follows.
4. Resume Output. The reset channel continues with `seq` 1.

The affected operation is completion unknown and is never retried
implicitly. If the flush is not confirmed, the host MAY repeat the whole
sequence once; the limit of 8 reset writes covers both attempts. If it
still fails, or if old I/O cannot be joined, stop Output on the whole
interface and report an interface-wide fault. Only a new USB session,
started explicitly by the user as described above, clears it.

#### After a USB reset or disconnect

The [device events](../docs/reference/openhidbus-protocol.md)
differ in what the adapter could still do, but a host often cannot tell
them apart: many stacks report each as a removal followed by a new
arrival, possibly with a new handle or path.

* **Every event.** Treat each operation unresolved at the event, on
  every channel, as completion unknown, and surface it separately from
  timeouts and bus errors. Before further transfers, reacquire
  ownership, read a fresh Device Identity report and channel INFO, and
  invalidate all cached configuration, epoch and diagnostic baselines.
  This barrier does not undo peripheral effects or authorize replay.
* **Removal.** Report a removal of the interface as a disconnect, not as
  a reset. The adapter may have lost power, so an interrupted transfer
  may have stopped within a byte, without STOP or select deassertion:
  report target state as unknown.
* **Host-requested USB reset** of an adapter the host saw stay attached:
  the device aborted active work safely, unless INFO then shows
  `controller_state` 1.
* **Identity.** An arrival after a removal may be a different adapter.
  Reapply settings kept for an adapter, such as target configuration or
  a channel assignment, only after the user or application confirms it
  is the same unit; a matching nonzero `device_uid` supports that
  decision but, as [Device Identity](../docs/reference/openhidbus-protocol.md)
  notes, does not prove it alone.

### Channel reset procedure

**When to reset.** The host MUST reset the channel:

* after acquiring ownership, before its first clock write or command. An
  exclusive open does not prove that a previous owner left the channel
  idle;
* after completion unknown: a timeout, or a lost or invalid response;
* after an IN endpoint clear, before that channel's next data request or
  clock write; apply the [IN-clear recovery rule](../docs/reference/openhidbus-protocol.md)
  before the backend resumes Input delivery or accepts new Output or clock
  writes;
* after an OUT endpoint clear, if the channel has an unresolved request or
  response, including a partially sent request; apply the
  [OUT-clear recovery rule](../docs/reference/openhidbus-protocol.md) before
  the backend resumes Input delivery or accepts new Output or clock writes;
* to clear inhibition (`controller_state` 1).

A continuing session needs no reset between transfers unless recovery
requires one.

**Procedure.** The wire request and the device obligations are defined in
[Channel reset](../docs/reference/openhidbus-protocol.md). Only the channel
owner writes resets, and a host MUST make at most 8 reset writes per
recovery, including retries. Each attempt starts from a settled baseline
and expects exactly one epoch increment. At `0xffffffff`, reset is
unavailable until a new USB session or adapter power cycle. A USB reset
invalidates the baseline: rediscover rather than comparing epochs across
USB sessions.

1. Hold exclusive ownership of the channel. Before submitting the reset,
   stop submitting, then cancel and join every Output write for the channel
   so that none can still reach the device. Settle all earlier channel
   Feature writes, including during ownership handoff, as required by
   [Feature write ordering](#feature-write-ordering).
2. With a finite deadline, wait for any previous reset to finish. Read
   a fresh INFO snapshot with `controller_state` 0 or 1 and note its
   `reset_epoch` as `E`. This is the settled baseline for one attempt.
3. Submit one reset write and require positive acceptance (successful
   USB control completion). An epoch change alone cannot acknowledge
   a stalled or timed-out write. A host MAY retry after a stall
   or timeout within the limit of 8 writes, but only by returning to
   step 1 and taking a new baseline.
4. Keep reading Input reports throughout, so that sibling results are
   delivered; for this channel no request is outstanding, so every report
   is stale and discarded.
5. After positive acceptance, poll INFO within `operation_ms` plus a
   host margin. Require `reset_epoch == E + 1` and state 0
   before resuming. State 1 at that epoch proves reset
   completion but not readiness; the host MAY make one
   further recovery attempt, starting again at step 1. Otherwise report
   inhibition and stop. On timeout, unexpected epoch or USB session
   change, do not resume using this baseline.
6. Send the next command with `epoch` set to the confirmed
   `reset_epoch` and `seq` 1, as in
   [choosing transaction IDs](#choosing-transaction-ids).

Expected host decisions (`SET_REPORT` writes to the channel INFO report):

| Control and INFO sequence | Host decision |
| --- | --- |
| Prior owner's reset still pending, then INFO moves from state 2 at epoch 7 to state 0 at epoch 8 | Use epoch 8 as the baseline only after earlier writes are settled; still submit and confirm a new reset |
| Baseline 8; `SET_REPORT` stalls or times out; INFO shows state 0 at epoch 9 | Do not resume from this observation; a permitted ordinary retry requires settling and a new baseline |
| Two device-side reset writes join while state 2 at epoch 8 | Publish one completion at epoch 9; a host following the steps above does not deliberately overlap reset writes |
| Baseline 255; accepted `SET_REPORT`; same USB session shows state 0 at epoch 256 | Resume with `epoch` 256 and `seq` 1; discard any late Input report with the older epoch |
| Baseline `0xffffffff`; reset write stalls | Do not retry a reset in this session; existing epoch operations may continue, otherwise require a new USB session or adapter power cycle |

Epochs do not separate USB sessions, so each backend must demonstrate
that a newly opened handle receives no Input report queued before it was
opened.

For example, after losing the response to `id` `0x0305` (epoch 3,
`seq` 5) on I²C 0, settle earlier
writes and read the baseline from Feature `20` (epoch 3). After the reset
write completes successfully, keep discarding Input `0x21` while polling
for epoch 4 and state 0. The next transfer uses `id` `0x0401`; a late
response with `id` `0x0305` is discarded as stale. I²C 1 and the SPI channels continue without rediscovery.

### Recovery limits

OHBP does not promise that a host can recover every bus failure. It
promises that every failure is detected where the bus allows it and
reported honestly: each request ends in a definitive result or
*completion unknown*, and the channel's condition is visible in INFO.

* Recovery is bounded to a [channel reset](../docs/reference/openhidbus-protocol.md) and one further
  reset after an inhibited result. Board firmware MAY provide other
  recovery outside OHBP, but an OHBP request MUST NOT trigger it.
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
| SDA or SCL held low | BUS_BUSY, persisting after a reset | Report the bus as held and stop; 0.1 has no bus clear |
| Another master holds the bus | BUS_BUSY or ARBITRATION_LOST | Report; retry only BUS_BUSY, within the bound above; never retry ARBITRATION_LOST automatically |

**SPI.**

| Condition | What INFO and results show | Host action |
| --- | --- | --- |
| Effects of an aborted or lost exchange | Completion unknown; the reset ends the select but never reveals how far the target got | Reset; never replay automatically; report the operation as unknown. Target-specific resynchronization, such as a flash reset command, is an application decision |
| Controller cleanup keeps failing | `controller_state` 1 after two resets | Report the channel inhibited and stop |
| Target absent, not driving its output, wired for another mode, or clocked too fast for the wiring | OK with wrong or constant data; SPI has no acknowledgement | Not detectable by OHBP; the application validates data, for example by reading an identification register |
| A select or clock line driven by other hardware | Nothing | Not detectable; this profile assumes the adapter is the only SPI master |

A host library MUST surface every **observable** failure condition above
as a distinct error, not as a generic timeout. Conditions that the protocol cannot observe
(such as an absent SPI target on an electrically successful exchange)
preserve OK and the received bytes; target identification and data
plausibility belong to the application.

## Part 2: Host conformance

Host vectors use the naming rule in
[OHBP conformance](openhidbus-conformance.md) and run against fakes of
the device and HID backend; hardware runs are separate evidence.

| Prefix | Rule source | Minimum coverage |
| --- | --- | --- |
| `HOST-ID` | [Identifying an OHBP interface](#identifying-an-ohbp-interface), [validating the Device Identity report](#validating-the-device-identity-report) | Fingerprint match and each mismatch; every Device Identity rejection, including a count of 17 while 16 is accepted; incomplete evidence permits only a manual identity read, never channel INFO |
| `HOST-INFO` | [Validating INFO](#validating-info), [caching controller state](#caching-controller-state) | One rejection per family field check; a late snapshot does not replace a newer verified state |
| `HOST-DIAG` | [Reading diagnostics](#reading-diagnostics) | Deltas correct across a 32-bit wrap; a new baseline after a USB reset; counters never used for control decisions |
| `HOST-REQ` | [Building requests](#building-requests), [trust](#trust) | Report ID sent exactly once under each backend buffer convention; each Feature write has one nonzero field; no probe during discovery or as a fallback; an undemonstrated backend fails locally, including for a 64-byte channel |
| `HOST-RESP` | [Validating a response](#validating-a-response) | One invalid-reply case per listed condition, each surfaced as completion unknown; a valid response of every status accepted |
| `HOST-CTRL` | [Feature write ordering](#feature-write-ordering), [host clock configuration](#host-clock-configuration) | A delayed clock write cannot be bypassed by read-back or unfenced reset after timeout; settled and unsettled outcomes; two targets needing different settings on one channel; sibling results unaffected |
| `HOST-OUT` | [Shared OUT recovery](#shared-out-recovery) | With a report above 64 bytes: one Output submission in flight per interface; the interface owner performs the initial all-channel reset and flush once, while a discovery-only host or a host with no usable Output channel performs no flush; after an unconfirmed write, sibling Output stops, the affected channel is reset and one flush sent before Output resumes, with no sibling reset; in a broker, a later channel handoff resets only that channel unless an uncertain write requires interface recovery; an unconfirmed flush repeats the sequence at most once, then an interface-wide fault; the uncertain operation never retried. With every report at most 64 bytes, no flush and an ordinary channel reset |
| `HOST-RST` | [Channel reset procedure](#channel-reset-procedure) | Every row of the expected host decisions table; epoch increments without wrapping and exhaustion at `0xffffffff`; lost control completion; a late old Input report discarded as stale after the new epoch; first request with the confirmed epoch and `seq` 1; at most eight writes per recovery; INFO polls paced as in host waits |
| `HOST-OWN` | [Ownership and transaction IDs](#ownership-and-transaction-ids) | Stale `id` discarded without being treated as an invalid reply and counted; a stale report with the current epoch reported as a fault; STALE_EPOCH reported as an ownership error, not resubmitted, and followed by a reset; `seq` wrapping 255 to 1; wrong echoed fields with a matching `id` treated as invalid; handle-queue overflow treated as completion unknown |
| `HOST-REC` | [Recovery limits](#recovery-limits) | Each observable condition surfaced as a distinct error; bounded BUS_BUSY retry; no automatic USB reset |
| `HOST-USB` | [After a USB reset or disconnect](#after-a-usb-reset-or-disconnect) | Unresolved work on every channel reported as completion unknown; a removal reported as a disconnect with target state unknown; fresh Identity and INFO before any transfer; per-adapter settings not reapplied to an arrival without confirmation |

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
