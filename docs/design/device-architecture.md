# Device architecture

This is the target firmware design for OpenHIDBus adapters. The
[protocol reference](../reference/openhidbus-protocol.md) governs wire format
and observable behavior; the [device reference](../reference/openhidbus-device.md)
gives generic implementation guidance. FreeRTOS, a USB-owner task and one
task per channel are project choices, not protocol requirements. The design
does not prescribe a file layout or internal API. See the [system design](architecture.md)
for shared boundaries and [Pico firmware status](../../firmware/implementation-status.md)
for the current implementation.

## Context and boundaries

![Target device architecture: a host communicates across the vendor-neutral OHBP USB HID trust boundary with an adapter. A USB backend connects through a USB abstraction to the USB-owner task, which dispatches to one FreeRTOS task per I2C or SPI channel. Channel tasks coordinate shared resources and use platform integration and a separate vendor SDK to access controllers and pins. The bus pins cross an electrical safety boundary to peripherals.](../diagrams/device-architecture.svg)

The diagram shows logical interactions, not a guarantee of parallel execution.
The USB backend and SDK are dependencies distinct from the protocol, FreeRTOS
kernel and board. The FreeRTOS port and platform integration depend on the
selected MCU and SDK.

The USB interface is a trust boundary: the host can send malformed input, and
access to the interface can cause physical bus activity. The bus pins are a
separate electrical and safety boundary. Peripherals can hold lines, NACK,
stretch clocks or react to even an address-only probe. The adapter cannot infer
that a transaction is harmless from its address or length.

| Boundary or concern | Vendor-neutral contract | Vendor-specific choice |
| --- | --- | --- |
| Host to adapter | OHBP defines the HID binding, reports, validation, statuses, sessions and recovery. Its vendor-defined HID usage page is not specific to one hardware vendor. | USB controller, product identity, stack, driver and connector. |
| USB abstraction to backend | Preserve control stages, framing, endpoints and sessions without exposing stack APIs to channel logic. | SDK or external USB stack, controller driver, callbacks and report-ID conventions. |
| Protocol to bus execution | Execute the specified complete I²C or SPI operation; do not substitute unsupported operations. | MCU, SDK, controller, GPIO, DMA or software signaling, and execution interface. |
| Channel to shared hardware | Isolate channel state and settings; serialize shared resources and propagate unsafe conditions. | Controller and pin allocation, arbitration, locking and multiplexing. |
| Adapter to peripherals | Follow the protocol and advertised capabilities for bus effects, progress and safe state. | Electrical design, voltage, pull-ups, select wiring and polarity, and board-level recovery. |
| Internal execution | Preserve deadlines, ordering, state publication, transport and cleanup outcomes. | FreeRTOS port, tasks, interrupts, memory, watchdog and scheduling. |

Vendor freedom does not permit changes to wire identifiers, omission of
mandatory behavior, advertisement of unimplemented options, or weaker timing
and safe-state guarantees. OHBP requires no particular MCU, SDK, internal C
interface or operating system.

## Request and response flow

![Target request and response flow for one channel: the host sends Output reports; the USB owner assembles and accepts the request and hands it to the channel task. The task validates and reserves resources, executes a bus transaction, cleans up and publishes a response. The USB owner sends Input frames and clears busy at final-frame commitment, which does not guarantee delivery.](../diagrams/device-architecture-request-response.svg)

1. **Assemble.** The USB owner checks framing, lengths and order. Invalid or
   oversized messages do not start bus work.
2. **Admit.** The channel task validates the complete request in the
   [specified order](../reference/openhidbus-protocol.md#checking-a-request)
   and reserves resources within the remaining budget. A rejection starts
   no transaction.
3. **Execute and prepare.** Use committed settings and preserve START,
   repeated START, STOP and chip-select boundaries. USB frames never split a
   transaction; probes are explicit, supported operations, not fallbacks.
   After cleanup, commit the result, state and applicable counters before
   making the response eligible for Input.
   Report reliable progress and data without inventing bytes or implying
   rollback.
4. **Send.** The USB owner schedules eligible Input. Final-frame commitment
   ends busy; it does not guarantee delivery.

The diagram shows a transfer or exchange. Clock, configuration and reset
have separate execution paths; Feature reads return coherent snapshots
without starting or waiting for bus work.

The [task handoff](#task-ownership-and-handoff) defines publication and
counter ownership. The [device reference](../reference/openhidbus-device.md#running-a-request)
details request execution. Under the
[protocol time limits](../reference/openhidbus-protocol.md#time-limits),
`operation_ms` covers validation, waiting, execution, cleanup and response
preparation, not USB delivery. Set the execution cutoff early enough for
cleanup and preparation. Clocks, message limits and contention must fit that
budget; nominal bus time alone is insufficient.

## Logical responsibilities

| Component | Responsibility |
| --- | --- |
| USB owner and adapter session | Own USB and session policy, Device Identity, System Reset, framing, channel admission and fair response dispatch; coordinate session teardown. |
| USB abstraction and backend | Translate protocol-facing operations to an SDK or external stack and controller driver; preserve control, report, endpoint, buffer and lifecycle semantics and surface failures. |
| Channel protocol and tasks | Apply each channel's validation, settings and execution rules. Channel tasks enforce the cutoff and publish results; USB and channel tasks share protocol state through the handoff below. |
| Resource coordination | Reserve controllers and pins, serialize incompatible operations, isolate committed settings and propagate unsafe state without stale updates. |
| Platform integration and SDK | Bind USB and bus operations to board-specific controllers, pins, routing, timing and safe states using MCU drivers; report actual completion, progress and errors. |
| FreeRTOS runtime and port | Provide scheduling and synchronization through a port configured for the MCU; priorities, interrupts, memory and timing must support the protocol. |

These are responsibilities, not necessarily separate modules. Task isolation
does not guarantee parallel execution or a stoppable driver. A bus operation
must not block required Feature handling or another channel's deadline.

### USB abstraction and backend

The USB abstraction separates OHBP policy from an SDK or external stack; it is
not a new wire protocol or a requirement to build a stack. The backend and its
controller driver may use the SDK. Select a backend only if it exposes the
events and control needed for the
[USB HID binding](../reference/openhidbus-protocol.md#usb-hid-binding).

The boundary must preserve:

- **Descriptors and control:** the specified HID interface and advertised
  reports, Feature reads and writes, required stalls, and control-transfer
  setup, data and status outcomes. In particular, System Reset is accepted
  only at successful status-stage completion; aborted or superseded control
  transfers must not be reported as accepted.
- **Interrupt reports:** report ID, actual length and bytes, including any
  stack-specific report-ID convention; ordered OUT delivery and IN submission
  without adding a control-endpoint path for channel traffic. Malformed input
  is handled by OHBP rules, not silently repaired or replayed by the backend.
  The backend reports failures to deliver OUT in order separately from
  malformed reports it successfully delivers. Never halt an interrupt
  endpoint because of a report's length or contents.
- **Transmit buffer contents:** the USB owner clears unused bytes when it
  constructs a report. If the backend constructs or repacks the final report
  in its own storage, it must also initialize every unused transmitted byte
  before handing the report to the endpoint. Neither path may transmit
  leftover data. Receivers still ignore unused fragment bytes, including
  nonzero values, as specified by the
  [frame layout](../reference/openhidbus-protocol.md#frame-layout).
- **Ownership and completion:** distinguish submission to a software queue
  from commitment to the IN endpoint and from later completion or failure.
  Keep buffers valid for the backend's ownership lifetime. An API accepting a
  queued frame is not endpoint commitment. The boundary must permit duplicate
  history and busy state to be updated at final-frame commitment, before the
  host can receive that frame; a later completion callback is not that boundary.
- **Lifecycle and failure:** attach, USB reset, configuration and interface
  changes, suspend, resume and disconnect, plus transfer and endpoint errors.
  Events must retain enough ordering and generation information to fence stale
  callbacks and prevent old work from entering a new session. Surface failure
  rather than silently resetting the controller or retrying channel traffic.
  The backend must also let the USB owner prevent pending IN frames from being
  sent after System Reset acceptance, including frames already given to the
  endpoint, while respecting any remaining buffer ownership. Order the
  status-stage completion and the controller's IN transmission gate at the
  acceptance boundary, not at a later task notification. An IN transaction
  that has already completed before acceptance is distinct from one still
  pending. The controller must fence the latter before it can transmit after
  acceptance; a delayed USB-owner callback alone cannot provide this guarantee.
  A backend that cannot establish this ordering is unsuitable for the target.

Callbacks and event handoff must be bounded and non-blocking with respect to
bus tasks. The USB owner and channel logic remain responsible for coherent
Feature snapshots, OUT serviceability and fair IN scheduling. Verify backend
control stages, endpoint commitment and buffer lifetime before integration.

### Task ownership and handoff

Create one long-lived task per advertised channel and one USB-owner task.
Task creation and resource reservation must succeed before advertising a
channel; surface failures. Each channel has bounded storage for assembly, one
admitted request, response and state. Budget these, transport buffers and
driver scratch space before publishing limits.

- The USB task owns OHBP access to the USB abstraction and endpoints. It
  handles Feature reports and frames, assembles each channel's Output in order,
  and atomically marks the channel busy when a
  complete request is accepted. It records the acceptance time and hands an
  immutable request to that channel task without waiting for bus work. Further
  Output for a busy channel is dropped as required by the protocol.
- Each channel task validates its admitted request in protocol order and
  executes only that channel's commands. It acquires shared resources within
  the remaining budget, applies committed settings, performs the bus operation
  and cleanup, then assembles any required response privately. It publishes
  control and transaction counts at their event times. For a short or
  zero-sequence request, it signals
  the USB task to drop the request and clear busy together, without a response.
  Per-channel handoff does not add another request queue behind the busy gate.
  Resource coordination notifies affected waiters when shared hardware becomes
  unsafe. Order resource acquisition, the unsafe event and execution entry so
  a request still waiting at the event returns `CONTROLLER_INHIBITED` without
  bus setup; recheck safety at the handoff before execution.
- The USB task alone schedules ready Input frames. During an active,
  operational and unsuspended session, with no accepted System Reset or
  transport failure on the waiting channel, send at most one frame from each
  other channel ahead of its ready frame. If the host keeps reading under
  those conditions, every ready frame must eventually be sent. At final-frame
  commit, the USB task updates duplicate history as specified before clearing
  busy. Keep the committed frame stable for USB while the channel accepts a
  subsequent request; the next request must not overwrite data still owned by
  the transport. Reserve enough independent response and transport storage, or
  establish an equivalent ownership guarantee, before final-frame commitment:
  delayed completion of that frame must not prevent the next accepted request
  from preparing its response within `operation_ms`, when the protocol's
  deadline conditions apply. USB delivery remains outside that deadline.
  See the [endpoint fairness rule](../reference/openhidbus-protocol.md#interface-and-endpoints).
- The session owner coordinates initialization and teardown of shared channel
  state. The USB owner publishes transport-failure restrictions; resource
  coordination publishes unsafe shared-hardware events. The channel task
  commits a prepared response, result state and settings, and applicable byte
  and fault counts together before making any IN frame eligible. Order this
  commit with transport failure, session end, accepted reboot and unsafe
  hardware updates. If transport failure wins, there is no prepared response
  and no response-derived count; if preparation wins, later delivery failure
  does not undo those counts. A later unsafe event keeps its inhibition
  without altering an already determined reset result. Preserve unrelated
  event and discard counts. Publish coherent INFO with short, bounded
  synchronization; transfer buffer ownership explicitly and fence old work
  before reuse.
  USB callbacks must not wait for a channel task, controller lock, DMA or
  cleanup; Feature reads use coherent snapshots and do not wait for bus work.
  Shared-resource coordination must not hold locks across unrelated channel or
  USB work, and must account for priority inversion.

A separate task does not make an unbounded SDK call safe. Use a controller
operation with bounded completion or an abort mechanism that establishes safe
state within the cutoff and preparation budget. Without evidence, do not claim
the advertised deadlines or recovery guarantees.

#### Output disposition

The USB task distinguishes malformed reports delivered in order from a
backend ordering failure:

| Condition | Effect on partial assembly | Discard count |
| --- | --- | --- |
| Wrong-size report with a known data report ID | Preserve; drop the report before reassembly. | One |
| Unknown report ID | Preserve; drop the report before reassembly. | None |
| Malformed continuation on an assembling channel | Drop both the invalid frame and partial message. | Two |
| Backend cannot deliver OUT in order | Clear the partial message and apply the channel's [transport restriction](#transport-failure) until session end. | None for clearing the partial; count each later dropped report on the restricted channel. |

Apply the full [discard rules](../reference/openhidbus-protocol.md#counters),
including suppression after an accepted System Reset.

#### Pico and Pico 2 feasibility gates

These are admission criteria for the target, not claims about the current
firmware. Apply them separately to RP2040 and RP2350, including the selected
SDK and USB-stack revisions:

| Boundary | Required decision and evidence |
| --- | --- |
| Bus execution | Select bounded controller operations or an interrupt/DMA driver with a bounded abort. An SDK timeout alone does not establish STOP, idle hardware, line release or accurate progress. Verify those outcomes and keep unsafe hardware inhibited. |
| USB control and IN | Demonstrate validation before the status stage, acceptance ordered with the IN gate, and nonblocking callback handling. A backend must provide an earlier validation path as well as an acceptance event. |
| Scheduling and storage | Reserve each channel task and stack, complete request and response storage, and transport-owned final-frame storage. Bound worst-case interrupt masking, priority inversion, validation, shared-resource waiting, execution, cleanup and response publication under simultaneous channel and USB load. |
| Session identity | Select storage that remains valid across every supported powered MCU reset, including debugger and watchdog resets. Increment and publish atomically before a session becomes usable; verify reset sources and interrupted updates on both boards. Ordinary initialized RAM does not meet this requirement. |
| Reboot and suspend | Establish independently bounded reboot escalation and fencing of USB, controller and DMA work. Verify on each board that continuing work fits the USB suspend power budget, or that a bounded safe abort can precede power reduction. Preserve the required session state or detach and reattach. Verify the supported USB host and hub paths rather than inferring detach or resume behavior from a delay. |

The platform integration owner makes these release decisions independently.
Both boards start blocked at each gate until the respective decision and
observations are recorded. Passing on one MCU cannot unblock the other.

| Board target | Stop conditions and falsifying checks |
| --- | --- |
| Pico (RP2040) | Stop if the RP2040 USB controller/backend cannot stall invalid reset writes before acceptance and fence already armed IN at status completion. Delay the USB task with IN armed and poll immediately after acceptance. Stop if the selected session store repeats the prior ID after any supported powered restart or interrupted update. Stop if a stuck driver or DMA path prevents independent detach/restart, allows old work after restart, or violates the suspend gate. Inject those faults on RP2040. |
| Pico 2 (RP2350) | Stop on the same observable failures, tested with the RP2350 controller/backend, reset sources, retention domain and FreeRTOS port. Re-run the armed-IN race, powered restart and interrupted-update cases, and stalled cleanup and repeated suspend cases with Pico 2 instrumentation; do not inherit Pico's result or assumptions about retention and escalation. |

If a mandatory gate fails, choose another mechanism or leave that board
combination outside the supported target profile. For an optional bus
capability, reject its advertisement if its signaling or limits fail the
gate. The gates are decisions to make before claiming support, not evidence
that a mechanism has been validated.

For each supported workload, budget validation, scheduling, contention,
setup and bus time before cutoff, and cleanup, publication and margin after
cutoff, within `operation_ms`. Measure and retain the worst-case evidence.

#### Implementation decisions and exit gates

The target uses one USB owner and one task per channel. Implement each bus
driver as a bounded state machine with an independently triggered cutoff and
an abort path; a channel task may wait for its own driver but not run an
unbounded SDK operation. A driver must report whether START or SPI execution
actually occurred, reliable progress and whether old hardware work can resume.
If the controller cannot provide those facts, choose a different signaling
mechanism or reject that board capability rather than infer them from queue
submission. Preserve whole bus transactions and never replay them.

The driver reports where execution stopped, the first failure if known,
whether cutoff or suspend stopped it, confirmed progress, and whether cleanup
established safe state. The resource coordinator reports shared-hardware
waiting separately from the I²C driver's bus acquisition before START.
The channel task owns the final protocol status: apply the
[cutoff rules](../reference/openhidbus-protocol.md#time-limits) to that phase
and preserve the first failure when cleanup reaches safe state. For example,
an address NACK followed by failed STOP stays `ADDRESS_NACK` if the adapter
establishes safe release. If safe state cannot be established after execution
begins, return `INTERNAL` instead and inhibit affected channels. See
[status values](../reference/openhidbus-protocol.md#status-values).

Prototype the USB backend against the selected TinyUSB and controller revision.
An application HID class driver can be investigated for data-stage validation,
but a later task-level status callback alone cannot fence an already armed IN
endpoint at status completion. Demonstrate a controller-level acceptance and
IN-gate ordering before using that backend for System Reset. If that ordering
cannot be established, the backend fails the target gate; a wrapper or a
longer reboot delay is not a substitute.

For session identity, evaluate a reset-retained store with an atomic update
and integrity check. Watchdog scratch registers are a candidate for soft
reset, not established evidence for every powered reset source. Do not select
them for a board until reset-source behavior, ownership by the boot ROM and
SDK, interrupted writes and wrap are verified. If no store meets the required
boundary, the board cannot claim the session-ID guarantee.

Maintain separate Pico and Pico 2 run records. For each, report the exact SDK,
USB stack and FreeRTOS port, RAM and stack high-water marks, worst-case
validation/scheduling/bus/cleanup/publication times, and measured cutoff margin.
Exercise stalled controllers, concurrent traffic, suspend and reset races, and
capture USB and bus traces. A host-native model can verify state ordering but
cannot close the board gates.

### SDK and FreeRTOS integration

Keep OHBP framing, state, validation and bus semantics independent of the SDK.
Platform integration owns board pin routing and safe-state handling; SDK
callbacks and interrupts must not publish stale results. This boundary does not
require wrapping every SDK call.

Use the MCU's matching FreeRTOS port and configure scheduling, synchronization,
interrupts, storage and waits to keep USB service, deadlines and cleanup
bounded. An RTOS tick is not proof of bus timing or a substitute for controller
cutoff and cleanup. Synchronous, interrupt-driven and DMA drivers remain
implementation choices subject to the same contract.

### Bus capability boundaries

The session owner validates one capability description for the configured
interface before advertising it. Platform integration supplies the board,
controller and timing constraints. Derive Identity channel counts, HID
declarations, INFO capabilities and limits, and memory and task reservations
from that description. Cross-check them before exposing the interface;
reject configurations whose buffers, execution and cleanup cannot meet the
advertised limits. Freeze capabilities and limits within the session; update
only the runtime fields permitted by
[I²C INFO](../reference/openhidbus-protocol.md#i²c-info) and
[SPI INFO](../reference/openhidbus-protocol.md#spi-info).

Platform integration supplies the validated timing limits for runtime
settings as well as startup settings. Before execution, the channel task
checks the fixed advertised transfer limits at the
[requested I²C rate](../reference/openhidbus-protocol.md#i²c-clock) or at
the [lowest advertised SPI rate](../reference/openhidbus-protocol.md#spi-info)
with the requested delays. Include setup and scheduling before the cutoff,
and leave time for cleanup and response
preparation within `operation_ms`; the nominal wire-time inequalities alone
are not sufficient. In the protocol's validation order, reject an otherwise
valid I²C rate that cannot meet the cutoff with `UNSUPPORTED`, and an
over-budget SPI delay configuration with `LIMIT`. Neither rejection changes
committed settings, begins hardware work or increments the control counter.
Do not lower advertised limits, round the I²C rate or shorten SPI delays to
accept the request.

The channel protocol validates commands and advertised capabilities; platform
integration and the selected controller or GPIO implementation must perform
each advertised operation without approximating its bus behavior. These links
identify the governing contract, not additional requirements:

| Capability | Architecture responsibility and protocol boundary |
| --- | --- |
| I²C transfers | Preserve the specified [transfer forms](../reference/openhidbus-protocol.md#i²c-transfer), address handling, START, repeated START and STOP. Respect [bus acquisition and stretching](../reference/openhidbus-protocol.md#i²c-info) and the [I²C clock rules](../reference/openhidbus-protocol.md#i²c-clock). |
| I²C optional forms | Decode sentinels before sizing buffers. Advertise [count-prefixed reads](../reference/openhidbus-protocol.md#count-prefixed-read) or [read-direction probes](../reference/openhidbus-protocol.md#read-direction-address-probe) only when the platform can perform their exact in-transaction signaling and cleanup. |
| SPI configuration and exchanges | Apply [SPI configuration](../reference/openhidbus-protocol.md#spi-configuration) atomically at the protocol boundary, preserve committed settings on failure, and implement the requested [exchange](../reference/openhidbus-protocol.md#spi-exchange) and [clock selection](../reference/openhidbus-protocol.md#spi-clock). |
| SPI optional settings | Advertise [select polarity and disable](../reference/openhidbus-protocol.md#chip-select-polarity-and-disable), [three-wire mode](../reference/openhidbus-protocol.md#three-wire-mode), and [delays](../reference/openhidbus-protocol.md#spi-delays) only when the board and driver meet their respective signaling, timing and cleanup rules. |

Platform integration owns the physical SCK behavior when automatic select is
disabled, including during clock commands, `SET_CONFIG`, controller setup
and shared-controller pin routing. Those paths must not generate extra
edges; an externally selected device can see them even while every
adapter-controlled select is inactive. Permit only the protocol's specified
idle-alignment edge before exchange data and idle-restoration edge after an
abort or during channel reset, when SCK is not already at the required idle
level. Verify this at the affected bus pins before advertising disable
support. See the
[SCK edge rules](../reference/openhidbus-protocol.md#chip-select-polarity-and-disable).

## State, concurrency and lifecycle

![Target device channel state, concurrency and session and suspend lifecycle](../diagrams/device-architecture-state-concurrency-lifecycle.svg)

The diagram summarizes the **target**, not the current firmware. Admission
rules and complete state transitions are in
[channel states](../reference/openhidbus-protocol.md#channel-states).

- **Channel state.** A session starts with the clock not set (state 3), or
  inhibited (state 1) if unsafe. A reported clock value alone does not make
  state 3 ready (state 0). Resetting (state 2), busy and
  [transport restrictions](#transport-failure) are distinct.
- **Concurrency and publication.** Independent channel tasks may run
  concurrently; incompatible use of shared controllers or pins is serialized.
  Sharing must not start another channel's bus activity or replace its committed
  settings. Meet deadlines, Feature responsiveness, shared OUT and IN fairness;
  see [task ownership and handoff](#task-ownership-and-handoff). Publish coherent
  INFO and counters and keep prepared responses immutable. Inhibit every channel
  affected by unsafe shared hardware; an older result must not overwrite that
  event. A successful reset makes shared hardware safe and restores committed
  settings. If hardware becomes unsafe afterward, keep the successful response
  unchanged while inhibiting the channel. See
  [shared hardware](../reference/openhidbus-protocol.md#shared-hardware).
- **Sessions.** The session owner coordinates the cutover at the
  [protocol's USB session boundary](../reference/openhidbus-protocol.md#usb-sessions),
  including accepted same-value reconfiguration or alternate-setting requests.
  At that boundary the backend closes the old generation's admission and
  transmission gates: discard its queued OUT and prevent its pending IN
  from transmitting, even if armed. Order channel execution entry and the
  first hardware bus action against the same cutover. Stop already-started
  work; old deferred work must not start after cutover. Use an internal
  generation distinct from the wire session ID to fence late results and
  callbacks. Retain old state and buffers until endpoint, controller, DMA
  and task ownership ends. Newly delivered host traffic goes through normal
  new-session checks even if buffered by the host before cutover, unless
  an accepted System Reset still suppresses it.

  Initialize the new session with no old requests, partial messages,
  responses, sequence history or transport restrictions. Zero counters,
  initialize channel state and SPI defaults, and publish one new ID in Device
  Identity and every INFO snapshot. Install that state and published view
  before the backend admits the first new-generation Output; do not wait
  for the host to read Feature reports. An accepted System Reset still
  keeps channel admission closed.

  Switch the published view without waiting for cleanup. The resource
  coordinator owns physical health independently of USB generation:
  if old work still owns the hardware or safe cleanup is unconfirmed,
  start its dependent channels inhibited. Discard old command results,
  but apply a newly observed cleanup failure to the dependent channels
  in the active session without copying old counters or settings. Do not
  start bus work until isolation and safety are established and the
  applicable channel recovery succeeds. Detach if a valid new session
  cannot be established.
  Consecutive IDs differ while power is maintained, including across MCU
  restart, but neither authenticate a peer nor exclude host-buffered traffic.
  See [USB sessions](../reference/openhidbus-protocol.md#usb-sessions).
- **Suspend.** Preserve session state, partial messages and prepared responses,
  or detach and reattach. Synchronize suspend with execution entry, including
  shared-resource waiting. If suspend wins, preserve the unstarted request,
  validation and busy state, and remaining budget; resume without a timeout
  caused only by the suspended interval. For work already in execution,
  platform integration determines whether the board can finish within the
  USB suspend power budget and the existing cutoff. If it cannot, use the
  bounded abort and cleanup path before lowering power; do not pause a bus
  transaction. If the board cannot meet either path, it fails the suspend
  feasibility gate. Count execution, cleanup and response preparation during
  suspend toward `operation_ms`, but
  exclude other suspended time, including over repeated suspend/resume cycles.
  See [suspend and resume](../reference/openhidbus-protocol.md#suspend-and-resume).

## Failures, reset and safe state

Bus faults, shared-resource contention and transport failure are different
conditions. Preserve the protocol status and confirmed progress, including
unknown completion where applicable. If delivery fails, the host may not know
whether an operation ran; neither a fresh INFO read nor a reset undoes it.
Do not automatically replay work.

### Transport failure

When the adapter cannot process Output in order or deliver a complete response
for a channel, the USB owner and channel protocol mark that channel inhibited
and retain a separate transport-failure restriction until the session ends.
They accept no further Output and send no Input on that channel, while Feature
reads remain available. A channel reset cannot clear the restriction because it
uses the restricted channel path. Follow the
[adapter-side transport failure](../reference/openhidbus-protocol.md#transport-failures)
rules rather than treating every host timeout as proof of this condition.

The USB owner discards queued Input for the restricted channel and orders
publication of the restriction with the backend's transmission gate. A
frame already transmitted before the restriction took effect stays sent.
An armed frame that has not transmitted must be fenced at the endpoint,
not just removed from a software queue. Keep its buffer owned until the
backend releases it. Fence the failed channel without dropping another
channel's frames or stopping its service. A backend unable to establish
this ordering on the shared IN endpoint does not meet the target.

Order the restriction against execution entry and the initial hardware start.
If it wins before execution, discard the unstarted request and return any
resource grant without bus setup; the request must not start later. If work
has already entered execution, the channel task remains responsible for
stopping it safely. Request a bounded abort, or let the transaction finish
within a bounded driver window if that is the safe stop path. Do not start a
deferred transaction after the restriction takes effect. Keep controller and buffer ownership through
cleanup; release resources to peers only after safety and isolation are
established. If safety cannot be established, the resource coordinator
inhibits every dependent channel and prevents reuse until recovery. The
transport-failed channel does not send a response. Counts for events that
already happened still stand; apply the preparation commit rule to byte and
fault counters. Do not extend the transport restriction to unaffected peers.

### Bus abort and safe state

After an abort, safe state includes an idle controller and DMA with no late
completion, released I²C lines, or stopped SPI clocks and inactive
adapter-controlled selects, as applicable. For I²C, attempt STOP after START
only while still controlling the bus; after arbitration loss send neither STOP
nor further clocks, and never perform automatic bus clearing. Follow the
[I²C error rules](../reference/openhidbus-protocol.md#i²c-errors).
In SPI three-wire mode, release the shared data line on completion or failure
before preparing the response or accepting another request. On an SPI abort
with an asserted select, stop clocks, release the select, then restore SCK to
idle; follow the separate rule when
automatic select is disabled. See [SPI errors](../reference/openhidbus-protocol.md#spi-errors)
and [three-wire mode](../reference/openhidbus-protocol.md#three-wire-mode).
A released line does not guarantee that an external device has released the
bus. If safety cannot be established after execution begins, inhibit affected
channels and, when a response is required, report `INTERNAL`. External selects
are outside the adapter's control.

### Channel reset

Channel reset is an ordered channel command, not a way to interrupt the
current request or flush transport. It keeps the session and restores
committed settings on success. Board-specific safety conditions determine
whether it can be attempted. The host or operator decides on recovery at the
permitted boundary; do not implicitly reset or retry a potentially executed
operation.

At execution entry, after validation and shared-resource acquisition, the
channel task publishes state 2 and the single control-counter increment
together before starting recovery. A reset rejected or still waiting for
resources changes neither. An unsafe shared-hardware event can replace
state 2 with inhibition while recovery runs.

The channel task and resource coordinator order the reset's success decision
with unsafe-hardware events, separately from preparing the response. Commit
success only with confirmation that the hardware is safe for every dependent
channel and that this channel's committed clock and any SPI settings have
been restored, after any unsafe event ordered before success. If a new
unsafe event wins that ordering, the prior confirmation cannot authorize
`OK`; recover again only if safe and within the original budget, or report
the applicable failure. If success wins, a later event inhibits affected
channels without changing or delaying the `OK`, even before preparation.
Commit the applicable state before offering the response to IN without
overriding that inhibition. A successful reset restores only that channel's
eligibility; other inhibited channels sharing the hardware still need their
own resets. See
[channel reset](../reference/openhidbus-protocol.md#channel-reset) and
[shared hardware](../reference/openhidbus-protocol.md#shared-hardware).

### System Reset

System Reset is an adapter-wide reboot. Once accepted, teardown and reboot
take precedence: USB reconfiguration cannot cancel, restart or delay them.

#### Accept and fence traffic

The backend and session owner share an accepted-reboot latch whose transition
is ordered with successful status-stage completion and the IN gate. Pending
data-stage state is separate: an aborted or superseded transfer must not set
the latch or suppress normal channel processing. At acceptance, publish the
latch to the control callbacks, OUT admission and channel execution-entry
boundary without waiting for the USB-owner task. Order each execution entry
against that transition: work that entered first is stopped for reboot; work
that has not entered cannot start afterward. Entry alone does not authorize a
deferred bus start after acceptance: the platform must also order the initial
hardware start against the latch. Stop work already in progress; cleanup is
not rollback. Until detach, send no further Input and drop queued and new
Output before dispatch without counting discards.
Accessible System Reset reads ordered after acceptance return `Rebooting` and
further writes stall, even before the USB owner handles the notification.
The latch survives session reconfiguration until detach; stale callbacks cannot
clear it. The backend and platform must establish these guarantees without
blocking a control callback on bus work or cleanup.

#### Detach and restart

Give bus cleanup, endpoint and DMA fencing, and reset preparation separate
finite bounds. If any phase fails or exceeds its bound, continue to detach and
restart rather than waiting indefinitely. The platform must provide a bounded
escalation path that works even if the ordinary USB or driver path is stuck.
Keep suppressing channel traffic until detach, and do not reuse transport-owned
storage while it can still be accessed. Detach long enough for the supported
host path to notice removal. On restart, isolate old controller and DMA work
before reuse; start affected channels inhibited if their hardware is unsafe.
Reattach with a new session even if bus cleanup failed, without
claiming that the bus or attached peripherals were reset. A platform unable to
guarantee these outcomes cannot claim the accepted-reboot behavior. See the
[device reboot guidance](../reference/openhidbus-device.md#reboot-and-watchdog),
[reset contract](../reference/openhidbus-protocol.md#reset) and
[System Reset](../reference/openhidbus-protocol.md#system-reset-report-0x02).
A reset is not rollback and does not reset peripherals. A watchdog or physical
recovery path is a platform decision, not a substitute for accepted reboot and
cleanup.

## Design trade-offs

| Choice | Benefit and cost |
| --- | --- |
| USB abstraction over an existing stack | Separates OHBP policy from SDK and library APIs, but each backend must expose the required control stages, endpoint commit, lifecycle events and buffer ownership; a wrapper cannot manufacture missing guarantees. |
| Complete-message buffering | Allows validation before bus work and decouples USB framing from transactions, but consumes bounded memory per active channel. Advertised limits must fit retained storage. |
| One task per channel | Isolates channel execution from the USB task and other channels, but adds a stack and scheduling cost per channel and requires synchronization, bounded waits and fencing of late completions. Shared hardware may still serialize work; task separation alone cannot enforce deadlines. |
| Controller versus GPIO signaling | A controller can provide hardware-timed transfers; GPIO may implement an operation the controller cannot express. Either choice must meet the same transaction, timing and cleanup contract, verified on the actual board. |

## Security, observability and deployment

OHBP provides no authentication or access control. Any process able to open
the interface may drive buses or request reboot; USB identity is copyable and
not proof of authorization. Apply OS access controls and physical protection
appropriate to the deployment. Validate all incoming IDs, lengths, arithmetic,
reserved fields, capabilities and state before using them or causing bus
effects.

INFO and protocol counters expose operational state, limits and failure
indicators, not payloads or target addresses. Counters can reveal traffic
patterns. Do not log bus payloads or target addresses by default. Vendor
diagnostics must not alter protocol-defined counter meanings or leak data
through them.

Document each board's pinout, voltage, pull-ups, chip-select defaults, shared
resources, supported features, clock and deadline limits, behavior during
reset and power loss, and safe recovery conditions. Establish the advertised
limits with controller and board measurements, including scheduling, cleanup,
clock stretching, SPI timing and supported host/hub re-enumeration; build
success or a configured delay is not such evidence. See
[board documentation](../reference/openhidbus-device.md#board-documentation).

## Verification

Use the [conformance coverage map](../reference/openhidbus-conformance.md#requirement-coverage)
to select applicable cases. In particular, use
[LC-025 and LC-061](../reference/openhidbus-conformance.md#request-lifecycle)
for unsafe hardware while waiting and the next request after final-frame commit,
[US-013](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)
for suspend during resource waiting, and
[RC-061 and RC-062](../reference/openhidbus-conformance.md#clock-and-recovery)
for the System Reset acceptance and stuck-cleanup boundaries. These cases
supplement, not replace, the target-specific interleavings below:

- **Concurrency and publication:** malformed and busy-channel traffic during
  other work; transport failure with Feature reads and channel reset attempts;
  unsafe shared hardware racing with response and reset publication; event-time
  counter snapshots, IN fairness, Feature responsiveness and deadlines under
  contention. Make hardware unsafe while a request waits, including immediately
  before acquisition, and verify inhibition before bus setup. Delay final-frame
  completion while accepting the next request; verify immutable transport data
  and response preparation within the applicable deadline.
  With a partial Output message pending, separately deliver a wrong-size
  report with a known ID, a report with an unknown ID, and a malformed
  continuation. Verify the disposition and discard deltas, including that
  the original END still completes assembly after either preassembly drop.
  Separately inject
  a backend ordering failure: verify session-long restriction on the affected
  channel, no discard for the cleared partial, and a discard for the next
  dropped report. See
  [TR-049, TR-053 and TR-059](../reference/openhidbus-conformance.md#transport).
  Race transport failure before and after the preparation commit; only a
  prepared response contributes response-derived counters. Check that Identity,
  HID declarations, INFO and reservations agree, and reject a capability
  description that exceeds the selected board's timing or storage budget.
  Race an unsafe event against reset success, separately before that decision,
  after it but before preparation, and after preparation. In the first case,
  require renewed confirmation or a failure; in the latter two, preserve
  `OK` and publish inhibition. See
  [LC-083 to LC-086 and LC-100](../reference/openhidbus-conformance.md#request-lifecycle).
- **Lifecycle and recovery:** Feature reads at session initialization,
  unstarted-request suspend, cutoff and unsafe-cleanup failures. Race suspend
  against resource acquisition and execution entry, on both sides of the
  boundary and across repeated suspend/resume. On each board, test the
  power decision during controller setup and cleanup: where finishing is
  permitted, verify it fits the budget; otherwise verify safe abort before
  reducing power. Check cutoff,
  status and response retention under the
  [suspend scenarios](../reference/openhidbus-conformance.md#usb-sessions-and-ownership).
  Exercise System Reset during
  active work, with pending IN and reconfiguration before detach. Delay the USB
  task's status-stage notification while the host polls an armed IN endpoint,
  submits OUT and reads or writes System Reset. Race acceptance against channel
  execution entry and a delayed initial bus start; include queued pre-acceptance
  Output. Verify that only already-entered work needs stopping, no deferred bus
  start crosses acceptance, the controller sends no post-acceptance
  Input, Output is dropped without discards, reads show `Rebooting` and further
  writes stall. Separately abort or supersede the control transfer before its
  status stage and verify normal processing continues.
  Inject failures and stalls separately in bus cleanup, endpoint and DMA
  fencing, and reset preparation. Verify bounded escalation, traffic
  suppression, detach and restart without treating unknown bus effects as
  rolled back.
- **Bus behavior:** I²C arbitration loss without automatic bus clearing;
  advertised I²C sentinel forms; and SPI settings, select, three-wire and abort
  boundaries. Exercise [I2-003](../reference/openhidbus-conformance.md#i²c)
  and [SP-057](../reference/openhidbus-conformance.md#spi) with a runtime rate
  or delay that passes the nominal timing formula but fails the board cutoff
  budget. Verify the corresponding rejection before execution, unchanged
  INFO settings and control count, and no controller or pin changes. With
  automatic select disabled, capture SCK through clock
  commands, `SET_CONFIG` and shared-controller routing changes, as well as
  exchange and abort. Verify no extra transitions and only the permitted
  alignment and restoration edges. Use [SP-061 and SP-062](../reference/openhidbus-conformance.md#spi).
- **USB backend and hardware:** control-stage acceptance and cancellation,
  required stalls, report-ID normalization, endpoint commitment versus
  completion, buffer lifetime and session fencing for each backend. For
  [TR-051](../reference/openhidbus-conformance.md#transport), reuse report
  storage containing a distinctive prior payload, including any backend
  repacking buffer, and verify that no old data appears in a shorter frame's
  unused bytes. Separately measure USB detach and bus waveforms on each
  claimed board and host path.

These scenarios are not evidence until run and recorded.
