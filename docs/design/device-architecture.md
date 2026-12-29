# Device architecture

This document describes a **target architecture** for OpenHIDBus adapter
designers, firmware implementers and reviewers. It separates the vendor-neutral
protocol from implementation and board choices. FreeRTOS, one task per channel
and a separate USB task are project choices, not OHBP requirements. Logical
components do not prescribe a file layout or API.

The [protocol reference](../reference/openhidbus-protocol.md) is authoritative
for wire format and observable behavior. The independent
[device reference](../reference/openhidbus-device.md) gives generic
implementation guidance. This architecture adds no wire requirements. The
[shared design](architecture.md#shared-hid-and-message-stream-design) describes
the HID and message-stream boundaries used on both sides. The
[Pico firmware mapping](#current-pico-firmware) below describes the current
implementation separately from the target.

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

The diagram illustrates a normal I²C transfer or SPI exchange; clock,
configuration and reset commands have their own execution paths. Feature reads
return coherent snapshots independently of bus execution and initiate no bus
work.

Assembly checks framing, bounded lengths and ordering; invalid or oversized
messages are handled as specified without bus execution. The channel task
checks the complete request in the
[specified order](../reference/openhidbus-protocol.md#checking-a-request) and
reserves shared hardware within the remaining budget. A rejection starts no
transaction.

Transfers use committed settings and preserve START, repeated START, STOP and
chip-select boundaries; USB frames do not split the bus operation. Send probes
only when explicitly requested and supported, never as a fallback. After
execution and cleanup, publish the result, state and response-preparation
counter changes coherently before exposing the response. Report reliable
progress and data without inventing bytes or implying rollback.

The [task handoff](#task-ownership-and-handoff) assigns publication and counter
updates; no byte counts are added when no response is prepared. The
[device reference](../reference/openhidbus-device.md#running-a-request) details
publication and counters, and the
[protocol time limits](../reference/openhidbus-protocol.md#time-limits)
distinguish response preparation from USB delivery. `operation_ms` must cover
validation, waiting, execution, cleanup and preparation, with a cutoff that
leaves time for cleanup. Chosen clocks, message limits and contention policies
must make those obligations achievable; nominal bus time alone is insufficient.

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
  publishes discard counts except after an accepted System Reset, and
  atomically marks the channel busy when a
  complete request is accepted. It records the acceptance time and hands an
  immutable request to that channel task without waiting for bus work. Further
  Output for a busy channel is dropped as required by the protocol.
- Each channel task validates its admitted request in protocol order and
  executes only that channel's commands. It acquires shared resources within
  the remaining budget, applies committed settings, performs the bus operation
  and cleanup, then publishes an immutable response with the result, state,
  byte counts and applicable fault count. It publishes control and transaction
  counts at their event times. For a short or zero-sequence request, it signals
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
  coordination publishes unsafe shared-hardware events. Channel tasks publish
  command results and settings without losing or double-counting those events
  or concurrent discard counts. Synchronize shared updates and INFO snapshots with
  short, bounded publication mechanisms; transfer buffer ownership explicitly
  at handoff and fence old work before reuse.
  USB callbacks must not wait for a channel task, controller lock, DMA or
  cleanup; Feature reads use coherent snapshots and do not wait for bus work.
  Shared-resource coordination must not hold locks across unrelated channel or
  USB work, and must account for priority inversion.

A separate task does not make an unbounded SDK call safe. Use a controller
operation with bounded completion or an abort mechanism that establishes safe
state within the cutoff and preparation budget. Without evidence, do not claim
the advertised deadlines or recovery guarantees.

#### Pico and Pico 2 feasibility gates

These are admission criteria for the target, not claims about the current
firmware. Apply them separately to RP2040 and RP2350, including the selected
SDK and USB-stack revisions:

| Boundary | Required decision and evidence |
| --- | --- |
| Bus execution | Select bounded controller operations or an interrupt/DMA driver with a bounded abort. An SDK timeout alone does not establish STOP, idle hardware, line release or accurate progress. Verify those outcomes and keep unsafe hardware inhibited. |
| USB control and IN | Demonstrate validation before the status stage, acceptance ordered with the IN gate, and nonblocking callback handling. The current TinyUSB HID SET_REPORT callback runs after the status stage in the inspected SDK; it cannot reject an invalid payload before acceptance by itself. A backend must provide an earlier validation path as well as an acceptance event. |
| Scheduling and storage | Reserve each channel task and stack, complete request and response storage, and transport-owned final-frame storage. Bound worst-case interrupt masking, priority inversion, validation, shared-resource waiting, execution, cleanup and response publication under simultaneous channel and USB load. |
| Session identity | Select storage that remains valid across every supported powered MCU reset, including debugger and watchdog resets. Increment and publish atomically before a session becomes usable; verify reset sources and interrupted updates on both boards. Ordinary initialized RAM does not meet this requirement. |
| Reboot and suspend | Establish an independently bounded reboot escalation path, powered-state retention, and fencing of USB, controller and DMA work. Verify the supported USB host and hub paths rather than inferring detach or resume behavior from a delay. |

For budgeting, the current two channels reserve 256 request bytes and 256
response bytes each, the SPI transfer arrays total 492 bytes, and the USB task
reserves 1,024 32-bit stack entries. These are only part of the RAM budget:
task control blocks, transport buffers, SDK state, additional channel stacks
and worst-case overlap must also fit. At the advertised minimum rates, the
nominal maximum combined I²C transfer uses 993 clock units, or 39.72 ms at
25 kHz, and the maximum SPI exchange takes 98.4 ms at 20 kHz with no requested
delays. These calculations are not measurements or deadline guarantees.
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
require wrapping every SDK call and is not yet complete in the current firmware.

Use the MCU's matching FreeRTOS port and configure scheduling, synchronization,
interrupts, storage and waits to keep USB service, deadlines and cleanup
bounded. An RTOS tick is not proof of bus timing or a substitute for controller
cutoff and cleanup. Synchronous, interrupt-driven and DMA drivers remain
implementation choices subject to the same contract.

### Bus capability boundaries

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

## State, concurrency and lifecycle

- **Per-channel state.** A session starts with each channel clock unset or
  inhibited if unsafe. Ready, inhibited, resetting and clock-not-set states
  have different admission rules; a reported clock value alone does not make
  a state-3 channel ready. Channel busy is distinct from INFO state.
- **Concurrency.** The target has one task per channel. The protocol permits
  independent channels to execute concurrently but does not require parallel
  execution. Shared controllers and pins still serialize incompatible work.
  Scheduling and contention must not compromise deadlines, Feature
  responsiveness, shared OUT handling or IN fairness. Hardware sharing must
  not cause another channel's bus activity or replace its committed settings.
- **Publication and ownership.** Provide coherent INFO snapshots and keep a
  prepared response immutable even if bus buffers change. Stop or fence old
  controller, DMA and callback work before reusing storage for a later request
  or session. Publish an unsafe shared-resource event promptly to all affected
  channels; a command result based on state before that event must not
  overwrite the inhibited state. A reset that is safe to continue may succeed
  only after it makes shared hardware safe and restores the channel's committed
  settings. Preserve intervening discard and other counter updates when
  publishing a result. If hardware becomes unsafe after a reset completed,
  keep the channel inhibited while delivering its successful reset response
  unchanged, as specified for
  [shared hardware](../reference/openhidbus-protocol.md#shared-hardware).
- **Sessions.** USB reset, disconnect, reconfiguration and adapter restart
  have the session effects specified in
  [USB sessions](../reference/openhidbus-protocol.md#usb-sessions).
  Ended-session work and responses must not leak into the next session. The
  session ID changes between consecutive sessions while power is maintained,
  including across MCU restart; it is not an authentication token or proof
  that host-side buffered traffic is absent. Session teardown fences channel
  tasks, controller activity and late callbacks before their state or storage
  can be reused; a session change does not replay an admitted operation. The
  session owner coordinates channel initialization at the new session boundary:
  clear old requests, partial messages, responses, sequence history and
  transport-failure restrictions; zero counters; establish the specified
  startup channel states and SPI session defaults; and publish the same new
  session ID in Device Identity and all INFO snapshots. Feature snapshots
  taken in the new session must reflect its ID and current state, starting
  with initialized state even before the first Output; switching the published
  view must not wait for bus cleanup. Stop old work, fence late callbacks and
  report an unsafe channel as inhibited rather than exposing stale or falsely
  ready state. If a valid new session cannot be established,
  detach instead of presenting it as operational. An accepted System Reset
  still prevents channel traffic across intervening session changes.
- **Suspend.** Preserve required session state, partial messages and prepared
  responses, or detach and reattach. For a complete request that has not begun
  execution, preserve the request, validation and busy state, and remaining
  time; resume it without reporting `BUS_TIMEOUT` merely because of suspend.
  The USB owner and channel task synchronize suspend with execution entry,
  including the transition from waiting for a shared resource. If suspend
  precedes entry, do not start execution until resume; retain the remaining
  budget and ensure resource-wait expiry cannot win merely because of the
  suspended interval. If execution entered first, apply the executing-work
  rule instead. Account for each repeated suspend and resume.
  A bus transaction must complete or stop safely, not pause mid-transaction.
  Time executing, cleaning up or preparing a response during suspend counts
  toward `operation_ms`; other suspended time does not. See
  [suspend and resume](../reference/openhidbus-protocol.md#suspend-and-resume).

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

### System Reset

System Reset is an adapter-wide reboot, accepted at the control transfer's
status stage. Teardown and reboot then take precedence even across USB
reconfiguration. The USB owner keeps accepted-reboot state outside the
session: until detach it drops Output, sends no more Input, returns `Rebooting`
to accessible System Reset reads and stalls further writes to that report. A
session change must not cancel, restart or delay the reboot. Stop bus work,
fence old work and pending IN frames, detach long enough for the supported host
path to notice removal, and reattach with a new session.

The backend and session owner share an accepted-reboot latch whose transition
is ordered with successful status-stage completion and the IN gate. Pending
data-stage state is separate: an aborted or superseded transfer must not set
the latch or suppress normal channel processing. At acceptance, publish the
latch to the control callbacks, OUT admission and channel execution-entry
boundary without waiting for the USB-owner task. Order each execution entry
against that transition: work that entered first is stopped for reboot; work
that has not entered cannot start afterward. Entry alone does not authorize a
deferred bus start after acceptance: the platform must also order the initial
hardware start against the latch. Work already in progress may require cleanup
to stop; that cleanup is not rollback. Drop queued as well as newly
arriving Output without counting discards, and prevent it from being dispatched.
Accessible System Reset reads ordered after acceptance return `Rebooting` and
further writes stall, even before the USB owner handles the notification.
The latch survives session reconfiguration until detach; stale callbacks cannot
clear it. The backend and platform must establish these guarantees without
blocking a control callback on bus work or cleanup.

Give bus cleanup, endpoint and DMA fencing, and reset preparation separate
finite bounds. If any phase fails or exceeds its bound, continue to detach and
restart rather than waiting indefinitely. The platform must provide a bounded
escalation path that works even if the ordinary USB or driver path is stuck.
Keep suppressing channel traffic until detach, and do not reuse transport-owned
storage while it can still be accessed. On restart, isolate old controller and
DMA work before reuse; start affected channels inhibited if their hardware is
unsafe. Reattach with a new session even if bus cleanup failed, without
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

## Current Pico firmware

The [firmware README](../../firmware/README.md) is the source for board
configuration, supported operations and build instructions. The following
mapping is an implementation snapshot, **not** evidence that the target
architecture or protocol is fully implemented:

| Logical responsibility | Current implementation |
| --- | --- |
| Startup and scheduling | [`main.c`](../../firmware/src/main.c) initializes the board and starts FreeRTOS. One statically allocated USB-owner task initializes TinyUSB after a 100 ms USB-controller reset interval. |
| USB, session and channels | [`src/app/usb/`](../../firmware/src/app/usb/) contains the descriptor, HID handling, session/channel state, separate bounded request and response buffers, framing and request dispatch. It calls TinyUSB directly rather than through the proposed USB abstraction. One I²C and one SPI channel are advertised. |
| Bus execution | The USB-owner task calls synchronous Pico SDK I²C/SPI functions. An additional [GPIO driver](../../firmware/src/drivers/i2c/i2c_probe.c) implements the advertised write-direction I²C probe; its electrical behavior is hardware-unvalidated. |
| Platform and configuration | [`src/platform/`](../../firmware/src/platform/) initializes controllers and pins; [`src/config/`](../../firmware/src/config/) selects the shared Pico and Pico 2 board wiring. SDK calls are also present in the USB-owner task, so the proposed boundary is not yet complete. |
| Vendor SDK and USB stack | The Pico SDK supplies hardware facilities for RP2040 and RP2350; TinyUSB supplies the device stack. They are separate from the protocol and FreeRTOS kernel, although their integration depends on the selected platform. |
| FreeRTOS runtime | The build integrates the pinned FreeRTOS kernel and selects a port for the target. [`FreeRTOSConfig.h`](../../firmware/src/integration/freertos/FreeRTOSConfig.h) configures the runtime; its presence alone does not establish deadline or concurrency guarantees. |

The present single-task synchronous dispatch does not implement the target's
per-channel tasks or isolate USB servicing or the other channel from a
blocking bus operation, so the target's responsiveness,
concurrency and deadline properties are not established. The current session
counter is initialized in ordinary firmware state, rather than a demonstrated
reset-surviving store. Suspend callbacks do not implement the target's
preservation or abort handling. System Reset currently starts a watchdog reboot
from the [HID callback](../../firmware/src/app/usb/usb_task.c). Once that
callback sets the reboot flag, the USB owner no longer dispatches queued
channel requests; [host-native tests](../../firmware/tests/test_channel_buffer.c)
cover the dispatch gate. Further reset callbacks do not restart the watchdog
delay; [validation tests](../../firmware/tests/test_request_validation.c)
cover that gate. This does not establish status-stage ordering,
in-flight cleanup, endpoint fencing or detach guarantees. These are
implementation gaps or unverified properties, not changes to the protocol.
The firmware now validates I²C and SPI requests before channel-state rejection
and checks I²C clock representability before changing the controller. These
focused changes do not establish the remaining timing, bus or lifecycle
guarantees. I²C short writes now return confirmed progress without starting a
combined read, and failed reads do not expose an unknown buffer prefix. The
channel is inhibited with `INTERNAL` on these failures because safe cleanup has
not been established. Inhibited channel reset is rejected because this board
backend cannot establish that recovery is safe. The GPIO probe attempts STOP
after a post-START failure within a separate cleanup budget unless arbitration
was lost; its physical waveform and timing remain unverified. A short SPI
completion, if one is reported, returns unknown write progress and zero
unverified read bytes. SPI clock selection considers all controller divider
combinations and INFO advertises the highest selected nominal rate at or below
1 MHz for the peripheral clock. Those rates and the controller programming
remain hardware-unverified. The blocking SDK paths still lack demonstrated operation
deadlines or hardware evidence of line release. I²C transaction counting
currently precedes the SDK call rather than confirmed START and can overcount a
failure before START.

## Verification

The existing host-native tests exercise per-channel buffers, request
validation, I²C clock preflight, the GPIO probe model and HID output decoding,
and a separate check inspects the HID descriptor. They do not establish device
conformance, electrical timing or safe recovery. The
[current conformance plan](../reference/openhidbus-conformance.md) describes
scenarios to execute; the [historical corpus](../../tests/conformance/README.md)
is not current-contract evidence. Hardware claims require recorded tests with
the relevant board, target, host and bus instrumentation.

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
- **Lifecycle and recovery:** Feature reads at session initialization,
  unstarted-request suspend, cutoff and unsafe-cleanup failures. Race suspend
  against resource acquisition and execution entry, on both sides of the
  boundary and across repeated suspend/resume. Exercise System Reset during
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
  boundaries.
- **USB backend and hardware:** control-stage acceptance and cancellation,
  required stalls, report-ID normalization, endpoint commitment versus
  completion, buffer lifetime and session fencing for each backend. Separately
  measure USB detach and bus waveforms on each claimed board and host path.

These scenarios are not evidence until run and recorded.
