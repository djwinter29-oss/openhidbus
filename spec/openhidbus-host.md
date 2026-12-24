# OHBP host implementation reference

This document is the host-side companion to the
[OpenHIDBus Protocol (OHBP) specification](openhidbus-protocol.md). It
specifies what a host library or application MUST do to use an OHBP
adapter safely: discovery, ownership, configuration, waits, recovery and
the planned language API profiles. The protocol specification remains
the authority for every wire layout, numeric assignment, status meaning
and device-observable state transition; if this document appears to
conflict with it, the protocol specification wins and the conflict is a
defect to report. Device obligations are in the
[device implementation reference](openhidbus-device.md).

Requirement levels and encoding follow
[Reading the contract](openhidbus-protocol.md#reading-the-contract).

## Contents

1. [Part 1: Required host behaviour](#part-1-required-host-behaviour)
2. [Part 2: Host API profiles (informative)](#part-2-host-api-profiles-informative)
3. [Part 3: Host conformance](#part-3-host-conformance)

## Part 1: Required host behaviour

Part 1 is normative for every OHBP host. A host that does not follow it
can misidentify a device, consume another owner's responses, replay an
operation with unknown completion or resume a channel before old reports
are drained, even when every report it sends is well formed.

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
4. one Output size and one Input size for all I²C and SPI data reports,
   each within the [report size](openhidbus-protocol.md#report-sizes) bounds;
5. no malformed known report pair and no report ID `0x00`.

**Verified interface.** After a fingerprint match, read the
[Device Identity report](openhidbus-protocol.md#device-identity-report-0x01) and
require that `product_id` and the channel counts agree with the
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
* MUST reject a wrong `product_id` or length, a count above 16, both counts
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

* Descriptor values and `product_id` identify the protocol; they do not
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

See the [wire examples](openhidbus-protocol.md#wire-examples) for concrete bus operations.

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

#### Validating INFO

Read INFO with a finite deadline. Before any
channel command, validate the descriptor, the length, every field, every
reserved byte and bit, and every reserved value. Each family lists its
field checks: [I²C](openhidbus-protocol.md#i²c-info-capabilities) and
[SPI](openhidbus-protocol.md#spi-info-capabilities). Fail discovery on any mismatch or failed
read. Newer minors follow the [INFO extension policy](openhidbus-protocol.md#info-extension-policy).

Hosts SHOULD cache validated capabilities for the open channel session
rather than reading them before every transfer; the clock, state,
`reset_epoch` and `line_state` are live. Hosts MUST show the I²C
`topology` to users, for example in device information, and SHOULD show
it before the first transfer on a general-purpose adapter.

#### Caching controller state

* Hosts MUST NOT let a late read replace a newer verified clock or state.
  Discard unordered snapshots for cache updates.
* A command result takes precedence over an earlier snapshot:
  CONTROLLER_INHIBITED establishes state 1; INTERNAL invalidates cached
  readiness but does not by itself prove inhibition.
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
first [channel reset](openhidbus-protocol.md#channel-reset), with the Input drain in host steps
4 and 6, is what separates it from the previous owner's reports; the
unpredictable initial ID only makes an accidental match after an
incomplete drain unlikely. Neither is a substitute for the other.

#### Handling CHANNEL_BUSY

* A host that receives `CHANNEL_BUSY` has violated, or observed a
  violation of, [single ownership](#ownership-and-concurrency), even if
  the echoed `id` matches one it sent. It MUST quarantine only that
  channel, preserve any already-received definitive result, re-establish
  exclusive ownership, and perform a [channel reset](openhidbus-protocol.md#channel-reset)
  before any further command. If no definitive result was received for an
  in-flight operation, treat it as completion unknown. It MUST NOT retry
  automatically. If the `id` is not one it sent, it MUST also report an
  ownership error.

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
* Feature reads and writes use a finite implementation-specific host
  deadline, because limits are not known before INFO is validated.
* For commands, budget request delivery, `operation_ms` and response
  delivery separately.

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
4. From step 1 until the drain in step 6, keep reading Input reports and
   discard those for this channel, without discarding sibling results.
   Keep the interrupt IN pipe polled throughout: the device publishes
   the new epoch only after any irrevocably armed old Input report has
   been transmitted, so a host that stops reading can delay its own
   reset completion and the delivery of sibling results.
5. After positive acceptance, poll INFO within `operation_ms` plus a
   host margin. Require `reset_epoch == (E + 1) mod 256` and state 0
   before proceeding to the drain. State 1 at that epoch proves reset
   completion but not readiness; after `reset` 1 the host MAY make one
   further recovery attempt, starting again at step 1. Otherwise report
   inhibition and stop. On timeout, unexpected epoch or USB session
   change, do not resume using this baseline.
6. Then drain, without waiting, every Input report for this channel that
   the OS received after the last read of step 4, and discard it.
7. Send the next command with the next ID of the channel's host sequence.
   The host MUST continue its sequence across resets and MUST NOT restart
   it, for example at 1.

Expected host decisions (`SET_REPORT` writes to the channel INFO report):

| Control and INFO sequence | Host decision |
| --- | --- |
| Prior owner's reset still pending, then INFO moves from state 2 at epoch 7 to state 0 at epoch 8 | Use epoch 8 as the baseline only after earlier writes are settled; still submit and confirm a new reset |
| Baseline 8; `SET_REPORT` stalls or times out; INFO shows state 0 at epoch 9 | Do not resume from this observation; a permitted ordinary retry requires settling and a new baseline |
| Two device-side reset writes join while state 2 at epoch 8 | Publish one completion at epoch 9; a host following the steps above does not deliberately overlap reset writes |
| Baseline 255; accepted `SET_REPORT`; same USB session shows state 0 at epoch 0 | Drain and resume only once ordering is proved |
| `SET_REPORT` carrying `reset` 2 loses its completion; INFO later shows both lines high | Report unknown clear outcome; do not resend or use the line sample as a recovery barrier |

The device withdraws or completes every irrevocable old Input report
before it publishes the new epoch, but a delivered report can still wait
in an OS buffer, driver queue or pending callback. A nonblocking drain
alone does not prove ordering across control and interrupt pipes: the
host backend MUST establish that no old Input report can become visible
*after* step 6, including under deliberately delayed completions. If the
backend cannot guarantee steps 1, 4 and 6 with that post-drain ordering,
keep the channel out of use rather than resuming. Continuing the ID
sequence is a second safeguard, not a substitute: an old report could
match a new request only after the sequence had advanced through all
65535 IDs. Each OS, backend and adapter must demonstrate these
guarantees, and that a newly opened handle receives no Input report queued
before it was opened, before claiming channel recovery.

For example, after losing the response to ID 5 on I²C 0, settle earlier
writes and read the baseline from Feature `20` (epoch 3). After the reset
write completes successfully, keep discarding Input `0x21` while polling
for epoch 4 and state 0. Once the ordered drain is complete, the next
transfer uses ID 6. I²C 1 and the SPI channels continue without rediscovery.

### Requesting an I²C bus clear

A [bus clear](openhidbus-device.md#bus-clearing) is an electrical recovery that can disturb
targets. Request it (`reset` 2) only by explicit user action, never
automatically, as a retry or on a shared bus, and only when the channel
advertises feature bit 4 with `topology` 1. One explicit user
authorization permits **at most one** `reset` 2 write. On uncertain
delivery, keep the channel quarantined and report the clear outcome as
unknown; INFO may be read for diagnostics, but never resend the clear. Treat interrupted target operations
as having unknown effects. Board firmware MAY also provide recovery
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
| Shared bus without monitoring | `topology` 0 without feature bit 3; BUS_BUSY | Refuse access |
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

## Part 2: Host API profiles (informative)

Part 2 describes the **planned** host library APIs. It is informative:
it adds no wire requirement, cannot relax Part 1 and does not override the
[protocol specification](openhidbus-protocol.md). No implementation of
these APIs or compatibility test exists yet. Where this part says MUST,
it states the planned library contract, which a library adopts by
claiming a profile; wire conformance does not depend on it.

The planned host has two user-facing layers: these language-specific
libraries, then a Python-first reference CLI that calls the Python library.
The [CLI proposal](../docs/cli.md) defines the separate command-line
contract; CLI code MUST NOT duplicate protocol or transport logic.

Each library enumerates one channel per `DeviceInfo` or selector;
entries for channels of one adapter share its single HID interface, and
the library demultiplexes Input reports by report ID to the owning
channel session. Sessions for independent channels MUST be usable
concurrently; each permits one outstanding request.

Every library implements Part 1 unchanged. In API terms it:

* exposes the adapter identifier, report ID, bus type, channel ID,
  firmware version (or unavailable), selected protocol version, I²C
  `topology` and `line_state` (as a live sample with its read time)
  separately;
* derives report IDs from the Device Identity counts, never from
  enumeration order or the USB interface number, and rejects ambiguous
  adapter matches;
* caches validated identity and capabilities per open session and keeps
  live clock and readiness per channel, following
  [caching controller state](#caching-controller-state);
* offers a [bus clear](#requesting-an-i²c-bus-clear) only as a separate,
  explicit call, never as part of reset, retry or open;
* invalidates a session after uncertain completion, treats unknown prior
  ownership as unclean and recovers with the
  [channel reset procedure](#channel-reset-procedure) without disturbing
  sibling sessions;
* treats a DUPLICATE it did not knowingly cause as uncertain completion,
  never a cue to resend;
* reports the [recovery limits](#recovery-limits) conditions as distinct
  errors and never resets the USB device automatically.

### Python compatibility goal

The goal is that an application using the supported `smbus2` and `spidev`
API profiles can run without source changes when its environment selects
the OpenHIDBus compatibility distribution and configures the adapter route.
The distribution will provide the import names `smbus2` and `spidev`.
Applications keep their existing imports and call sites; deployment selects
the HID adapter separately.

This is a bounded compatibility goal, not a claim that every application
using every `smbus2` or `spidev` feature will work unchanged. The support
matrix below is the contract. Calls outside it MUST fail explicitly before
bus activity; they MUST NOT appear to succeed or silently change bus
semantics. The first implementation MUST pin the upstream API versions
against which it tests source compatibility.

The existing constructor and open calls remain unchanged. Their integer or
path arguments are **logical selectors**, resolved by an explicit host-side
route configuration to a HID adapter, OHBP bus and, for SPI, chip select.
They do not assert that a Linux bus number or device node exists on the
current OS. For example, the route for `SMBus(1)` may identify one adapter
by its USB serial string and select that adapter's I²C controller.
`open_path` and path-valued `SMBus` selectors resolve through the same
configuration; arbitrary OS device paths are not interpreted as HID paths.
Each configured I²C or SPI selector resolves to one channel of an
adapter. Applications may open independent channels and use them
concurrently; calls sharing one channel remain serialized.

If a selector is ambiguous, absent or unsupported, opening MUST fail rather
than choosing the first discovered adapter. The route configuration format,
module distribution/package installation, and coexistence or replacement
rules for upstream `smbus2`/`spidev` remain to be designed. The no-source-
change goal applies only when deployment installs the OpenHIDBus shims in
the expected import environment, configures selectors, and uses operations
in the tested support matrix.

### I²C API

All handles on a channel share one session, lock and verified clock
cache, as [host clock configuration](#host-clock-configuration)
requires. Convert Hz to whole kHz exactly; a frequency that is not a
whole number of kHz fails locally. Write the clock only when the cached
value differs. Reject
empty reads, writes and empty phases of combined APIs locally rather than
turning them into probes or different transactions. Only an explicit probe
API, such as `write_quick`, may submit two zero lengths, and only when
feature bit 2 is advertised. An ADDRESS_NACK from a probe means no target
acknowledged the address; it is a normal result, not a channel fault.

#### Python: `smbus2`

Module and names: `smbus2.SMBus`, `smbus2.i2c_msg`.
The intended common call signatures and results are:

```python
SMBus(bus=None, force=False)
SMBus.open(bus)
SMBus.close()
SMBus.write_quick(i2c_addr, force=None) -> None
SMBus.read_byte(i2c_addr, force=None) -> int
SMBus.write_byte(i2c_addr, value, force=None) -> None
SMBus.read_byte_data(i2c_addr, register, force=None) -> int
SMBus.write_byte_data(i2c_addr, register, value, force=None) -> None
SMBus.read_word_data(i2c_addr, register, force=None) -> int
SMBus.write_word_data(i2c_addr, register, value, force=None) -> None
SMBus.read_i2c_block_data(i2c_addr, register, length, force=None) -> list[int]
SMBus.write_i2c_block_data(i2c_addr, register, data, force=None) -> None
SMBus.i2c_rdwr(*i2c_msgs) -> None
i2c_msg.read(address, length)
i2c_msg.write(address, buf)
```

`SMBus` MUST retain context-manager support and normal close behaviour.
`i2c_msg.read` exposes received bytes through the message object as in the
target API. The facade preserves seven-bit addresses and SMBus word
little-endian conventions. `force=None` and `force=False` are accepted for
call compatibility; `force=True` has no OHBP equivalent and MUST fail
explicitly.

| API operation | OHBP behaviour and support |
| --- | --- |
| `write_quick` | One [address probe](openhidbus-protocol.md#operations) (`w=0`, `r=0`); only when feature bit 2 is advertised, otherwise unsupported without bus access |
| `read_byte`, `write_byte` | One raw one-byte read or write |
| `read_byte_data`, `write_byte_data` | Register byte followed by read, or register plus value write |
| `read_word_data`, `write_word_data` | Register plus two data bytes; SMBus word byte order |
| `read_i2c_block_data`, `write_i2c_block_data` | Register plus fixed-size block; bounded by OHBP capabilities and the target API's length rules |
| `i2c_rdwr` with one write message | One `I2C_TRANSFER` with `r=0` |
| `i2c_rdwr` with one read message | One `I2C_TRANSFER` with `w=0` |
| `i2c_rdwr` with one write then one read to the same address | One atomic `I2C_TRANSFER` with both counts positive and repeated START |
| Other message sequences | Explicit unsupported-operation error unless a future OHBP command preserves their exact START/STOP semantics |

SMBus PEC, `read_quick` (address-read with no data has no OHBP
equivalent), SMBus variable-length block operations, process
calls, block process calls and host-notify semantics are not supported by
the initial OHBP commands. Their method names MAY be present for API shape,
but calls MUST raise a documented unsupported-operation exception without
touching the bus. A variable-length SMBus block read MUST NOT be emulated
as an arbitrary fixed-length raw I²C read.

Example application code, unchanged between the upstream imports and the
OpenHIDBus compatibility modules:

```python
from smbus2 import SMBus, i2c_msg

with SMBus(1) as bus:
    bus.write_byte_data(0x50, 0x10, 0xAB)
    value = bus.read_byte_data(0x50, 0x10)
    write = i2c_msg.write(0x50, [0x10])
    read = i2c_msg.read(0x50, 2)
    bus.i2c_rdwr(write, read)
    result = list(read)
```

#### C# / .NET: `System.Device.I2c`

The `I2cDevice` API below is defined by the .NET IoT
[`System.Device.Gpio` package](https://www.nuget.org/packages/System.Device.Gpio)
and documented in the [`I2cDevice` API reference](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice).
OpenHIDBus plans to implement an adapter for that API. The factory
`OpenHidBusI2c.Open(...)` is a proposed OpenHIDBus API, not an existing
`System.Device` method. Preserve the standard synchronous call surface:

```csharp
I2cDevice OpenHidBusI2c.Open(I2cConnectionSettings settings);

void I2cDevice.Read(Span<byte> buffer);
byte I2cDevice.ReadByte();
void I2cDevice.Write(ReadOnlySpan<byte> buffer);
void I2cDevice.WriteByte(byte value);
void I2cDevice.WriteRead(ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer);
void I2cDevice.Dispose();
```

Use the settings' logical bus selector to select the I²C channel, then
validate the target address against the advertised address modes and
apply the requested frequency exactly as an I²C clock write. `WriteRead` MUST map
to one atomic OHBP combined transfer. Unsupported selector, address mode,
speed or buffer length MUST raise a documented exception before bus access.
The package may provide async OHBP-specific methods as an extension; the
standard `I2cDevice` surface remains synchronous.

#### Rust: OpenHIDBus-native API

Rust has no standard-library I²C/SPI device API. The primary Rust host API
will therefore be an idiomatic OpenHIDBus API, not a copy of the Python or
.NET surface. It uses typed configuration, mutable device handles for
serialized operations, and `Result` with explicit errors. These names and
signatures are a project proposal, not an existing Rust ecosystem standard.

```rust
pub struct I2cSettings {
    pub address: I2cAddress,
    pub speed_hz: u32,
}

pub enum I2cAddress {
    SevenBit(u8),
    TenBit(u16),
}
```

Proposed method signatures (API sketch):

```text
Adapter::discover() -> Result<Vec<DeviceInfo>, Error>
Adapter::open(device: DeviceInfo) -> Result<Adapter, Error>
Adapter::i2c(settings: I2cSettings) -> Result<I2cDevice, Error>
I2cDevice::write(&mut self, data: &[u8]) -> Result<(), Error>
I2cDevice::read(&mut self, data: &mut [u8]) -> Result<(), Error>
I2cDevice::write_read(&mut self, write: &[u8], read: &mut [u8])
    -> Result<(), Error>
```

The application selects a `DeviceInfo` from discovery through its own
configuration or user choice; the library MUST NOT silently choose an
arbitrary interface. A `DeviceInfo` identifies one channel of an adapter;
multiple entries may share one adapter identifier and one HID interface.
Independent channels may run bus operations concurrently. `speed_hz` MUST
be a whole number of kHz and is written exactly as the I²C clock; a
stalled write or mismatched read-back is an error, never rounded.
Address variants validate against the advertised address modes. `write_read`
maps to one atomic OHBP combined transfer. Errors MUST distinguish local
invalid configuration, unsupported capability, device-reported bus status,
transport failure and unknown completion. No `no_std` device I/O is implied:
the `no_std` crate owns the protocol codec; this host API requires `std`.

### SPI API

#### Python: `spidev`

Module and name: `spidev.SpiDev`. The intended common surface is:

```python
SpiDev()
SpiDev.open(bus, device)
SpiDev.open_path(path)
SpiDev.close()
SpiDev.xfer(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.xfer2(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.xfer3(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.readbytes(n) -> list[int]
SpiDev.writebytes(values) -> None
SpiDev.writebytes2(values) -> None
```

Supported settings are `mode`, `max_speed_hz`, `bits_per_word`, `lsbfirst`
and `cshigh`. The OHBP mapping supports modes 0-3 when advertised,
eight-bit words, and advertised bit order and fixed chip-select polarity.
`cshigh` must match the selected line's advertised polarity; it cannot
reconfigure the line. `max_speed_hz` maps to the channel's
[clock ceiling](openhidbus-protocol.md#spi-channel-configuration): the
facade writes `floor(max_speed_hz / 1000)` kHz, capped at 65535, so the
clock never exceeds the request, and exposes the resulting `actual_hz`.
Values below 1000 Hz, or a stalled write, MUST raise an error; the facade
MUST NOT pick a faster rate. A nonzero per-transfer `speed_hz` is handled
the same way before that exchange. `bits_per_word` other
than 8 and settings such as `no_cs`, `threewire`, `loop`, `read0` and
`mosi_idle_low` MUST fail explicitly.

For a transfer within the adapter's advertised maximum:

* `xfer` and `xfer2` map to one `SPI_EXCHANGE`; they return one received
  integer per transmitted integer. The entire exchange uses one chip-select
  interval. Their platform-specific multi-chunk behaviours are not emulated.
* `xfer3`, `writebytes2` and any other arbitrary-length helper MUST reject
  data exceeding the advertised maximum. They MUST NOT split a logical
  transaction into multiple selects.
* `readbytes(n)` clocks `n` zero-valued dummy bytes and returns received
  bytes. `writebytes(values)` sends the values and discards received bytes.
* Nonzero `delay_usec` is unsupported in OHBP 0.1. It MUST fail before
  transfer.

Example:

```python
import spidev

spi = spidev.SpiDev()
spi.open(0, 0)
spi.mode = 0
spi.max_speed_hz = 1_000_000
received = spi.xfer2([0x9F, 0x00])
spi.close()
```

#### C# / .NET: `System.Device.Spi`

The `SpiDevice` API below is defined by the .NET IoT
[`System.Device.Gpio` package](https://www.nuget.org/packages/System.Device.Gpio)
and documented in the [`SpiDevice` API reference](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice).
OpenHIDBus plans to implement an adapter for that API. The factory
`OpenHidBusSpi.Open(...)` is a proposed OpenHIDBus API, not an existing
`System.Device` method:

```csharp
SpiDevice OpenHidBusSpi.Open(SpiConnectionSettings settings);

void SpiDevice.Read(Span<byte> buffer);
byte SpiDevice.ReadByte();
void SpiDevice.Write(ReadOnlySpan<byte> data);
void SpiDevice.WriteByte(byte value);
void SpiDevice.TransferFullDuplex(
    ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer);
void SpiDevice.Dispose();
```

Map bus selector, chip-select line, mode, eight-bit data width and frequency
to the configured SPI channel and its advertised capabilities.
Full-duplex calls
MUST preserve one select interval for the complete transfer. Read operations
clock zero-valued dummy bytes and discard writes' received data as the
standard abstraction requires. Reject unequal read/write buffer lengths,
unsupported widths and transfers over the adapter limit before bus
activity. `ClockFrequency` is written as the channel's clock ceiling in
whole kHz, rounded down; a rejected ceiling fails before bus activity, and
the produced rate is exposed through the OpenHIDBus-specific interface.

Async APIs, discovery details and richer OHBP status/progress belong in
additional OpenHIDBus-specific interfaces, not incompatible changes to
`System.Device` methods. Cancellation after submission does not imply
rollback; detailed APIs MUST expose uncertain completion.

#### Rust: OpenHIDBus-native API

The Rust SPI surface uses typed settings and explicit full-duplex buffers.
It is a project API, not an attempt to mirror `spidev` or the .NET method
names:

```rust
pub struct SpiSettings {
    pub chip_select: u8,
    pub speed_hz: u32,
    pub mode: SpiMode,
    pub bit_order: BitOrder,
    pub chip_select_active_high: bool,
}
```

Proposed method signatures (API sketch):

```text
Adapter::spi(settings: SpiSettings) -> Result<SpiDevice, Error>
SpiDevice::transfer(&mut self, write: &[u8], read: &mut [u8])
    -> Result<(), Error>
SpiDevice::transfer_in_place(&mut self, data: &mut [u8])
    -> Result<(), Error>
```

`transfer` requires equal buffer lengths and maps to one `SPI_EXCHANGE`;
`transfer_in_place` exchanges each byte in the same buffer. Both keep one
select interval for that call. `speed_hz` is a ceiling written in whole
kHz, rounded down, and the device's `actual_hz` is returned in device
information. Modes, bit orders, polarity, and
transfer lengths MUST be validated against discovered capabilities before
submission. Unsupported delay or multi-operation sequences return an
explicit error rather than being split or approximated.

The Rust crate MAY later provide optional adapters for `embedded-hal` 1.0
traits. Such adapters are not the primary API and MUST reject trait
operations whose transaction boundaries or delays cannot be represented
by OHBP 0.1. For `I2c::transaction`, where adjacent
operations of the same kind have no repeated START between them, map:

| Operations | OHBP request |
| --- | --- |
| One or more writes | One write; data concatenated, within `max_write` |
| One or more reads | One read; lengths summed, within `max_read` |
| Writes, then reads | One write-read, if feature bit 1 is advertised |
| Empty, a read followed by a write, or anything else | Unsupported-operation error without bus access |

`i2c_rdwr` messages are separated by repeated STARTs, so they are never
merged; only the sequences listed for `smbus2` are supported.

### Upstream API references

* [`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html)
* [`smbus2` operations](https://smbus2.readthedocs.io/en/latest/operations.html)
* [py-spidev API documentation](https://github.com/doceme/py-spidev/blob/master/README.md)
* [`.NET I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice)
* [`.NET SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice)
* [Rust API Guidelines](https://rust-lang.github.io/api-guidelines/)
* [`embedded-hal` 1.0 API](https://docs.rs/embedded-hal/latest/embedded_hal/) (optional adapter target, not the native API)

## Part 3: Host conformance

Host vectors use the naming rule in
[Conformance coverage](openhidbus-protocol.md#conformance-coverage) and run against fakes of
the device and HID backend; hardware runs are separate evidence.

| Prefix | Rule source | Minimum coverage |
| --- | --- | --- |
| `HOST-ID` | [Identifying an OHBP interface](#identifying-an-ohbp-interface), [validating the Device Identity report](#validating-the-device-identity-report) | Fingerprint match and each mismatch; every Device Identity rejection, including a count of 17 while 16 is accepted; incomplete evidence permits only a manual identity read, never channel INFO |
| `HOST-INFO` | [Validating INFO](#validating-info), [caching controller state](#caching-controller-state) | One rejection per family field check; a late snapshot does not replace a newer verified state |
| `HOST-CTRL` | [Feature write ordering](#feature-write-ordering), [host clock configuration](#host-clock-configuration) | A delayed clock write cannot be bypassed by read-back after timeout; settled and unsettled outcomes; two targets needing different settings on one channel; sibling results unaffected |
| `HOST-RST` | [Channel reset procedure](#channel-reset-procedure) | Every row of the expected host decisions table; epoch wrap; lost control completion; post-drain ordering under delayed completions; continued ID sequence; at most eight writes per recovery |
| `HOST-CLR` | [Requesting an I²C bus clear](#requesting-an-i²c-bus-clear) | One write per authorization; lost completion reported as unknown without resend; the three outcome facts reported separately |
| `HOST-OWN` | [Ownership and transaction IDs](#ownership-and-transaction-ids) | `CHANNEL_BUSY` quarantine preserving a definitive result; unknown `id`; handle-queue overflow treated as completion unknown |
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
