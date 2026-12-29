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

![Target request and response flow for one channel: the host sends Output reports; the USB owner assembles and accepts the request and hands it to the channel task. The task validates and reserves resources, executes a bus transaction, cleans up and publishes a response. The USB owner sends Input frames and clears busy at final-frame commitment, which does not guarantee delivery.](../diagrams/device-request-response.svg)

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

The channel protocol publishes control counts when a control command begins
execution, and transaction counts at I²C START or SPI execution entry. The USB
owner publishes discards when they occur, except after an accepted System Reset.
Byte counts and applicable fault counts are published with the prepared
response; if no response is prepared, no byte counts are added. Merge these
updates without losing or double-counting concurrent events. The
[device reference](../reference/openhidbus-device.md#running-a-request)
details publication and counters, and the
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
  endpoint, while respecting any remaining buffer ownership.

Callbacks and event handoff must be bounded and non-blocking with respect to
bus tasks. The USB owner and channel logic remain responsible for coherent
Feature snapshots, OUT serviceability and fair IN scheduling. Verify backend
control stages, endpoint commitment and buffer lifetime before integration.

### Task ownership and handoff

Create one long-lived task per advertised channel and one USB-owner task.
Task creation and resource reservation must succeed before advertising a
channel; surface failures. Each channel has bounded storage for assembly, one
admitted request, response and state.

- The USB task owns OHBP access to the USB abstraction and endpoints. It
  handles Feature reports and frames, assembles each channel's Output in order,
  publishes discard counts and atomically marks the channel busy when a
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
- The USB task alone schedules ready Input frames. During an active,
  operational and unsuspended session, with no accepted System Reset or
  transport failure on the waiting channel, send at most one frame from each
  other channel ahead of its ready frame. If the host keeps reading under
  those conditions, every ready frame must eventually be sent. At final-frame
  commit, the USB task updates duplicate history as specified before clearing
  busy. Keep the committed frame stable for USB while the channel accepts a
  subsequent request; the next request must not overwrite data still owned by
  the transport. See the [endpoint fairness rule](../reference/openhidbus-protocol.md#interface-and-endpoints).
- The session owner coordinates initialization and teardown of shared channel
  state. The USB owner publishes transport-failure restrictions; resource
  coordination publishes unsafe shared-hardware events. Channel tasks publish
  command results and settings without overwriting those events or concurrent
  discard counts. Synchronize these shared updates and INFO snapshots with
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
from the [HID callback](../../firmware/src/app/usb/usb_task.c); the required
acceptance, teardown and detach guarantees are not established. These are
implementation gaps or unverified properties, not changes to the protocol.

## Verification

The existing host-native tests exercise per-channel buffers, the GPIO probe
model and HID output decoding, and a separate check inspects the HID
descriptor. They do not establish device conformance, electrical timing or safe
recovery. The
[current conformance plan](../reference/openhidbus-conformance.md) describes
scenarios to execute; the [historical corpus](../../tests/conformance/README.md)
is not current-contract evidence. Hardware claims require recorded tests with
the relevant board, target, host and bus instrumentation.

Use the [conformance coverage map](../reference/openhidbus-conformance.md#requirement-coverage)
to select applicable cases. Target-specific validation includes:

- **Concurrency and publication:** malformed and busy-channel traffic during
  other work; transport failure with Feature reads and channel reset attempts;
  unsafe shared hardware racing with response and reset publication; event-time
  counter snapshots, IN fairness, Feature responsiveness and deadlines under
  contention.
- **Lifecycle and recovery:** Feature reads at session initialization,
  unstarted-request suspend, cutoff and unsafe-cleanup failures. Exercise System
  Reset during active work, with pending IN and reconfiguration before detach.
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
