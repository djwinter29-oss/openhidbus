# Device architecture

This document describes a **target architecture** for an OpenHIDBus adapter,
for device designers, firmware implementers and reviewers. It separates the
vendor-neutral protocol boundary from implementation and board choices. The
project's target assumes FreeRTOS is integrated; the protocol does not require
FreeRTOS or any other operating system. The project target uses one task per
channel and a separate USB task; this is not a requirement on other OHBP
adapters. Logical components are not a required file layout or API.

The [protocol reference](../reference/openhidbus-protocol.md) is authoritative
for wire format and observable behavior. The independent
[device reference](../reference/openhidbus-device.md) gives generic
implementation guidance. This architecture adds no wire requirements. The
[Pico firmware mapping](#current-pico-firmware) below describes the current
implementation separately from the target.

## Context and boundaries

![Target device architecture: a host communicates across the vendor-neutral OHBP USB HID trust boundary with an adapter. A USB backend connects through a USB abstraction to the USB-owner task, which dispatches to one FreeRTOS task per I2C or SPI channel. Channel tasks coordinate shared resources and use platform integration and a separate vendor SDK to access controllers and pins. The bus pins cross an electrical safety boundary to peripherals.](../diagrams/device-architecture.svg)

The I²C and SPI tasks illustrate channel families; the number of tasks follows
the channels the adapter advertises. Arrows represent logical paths in both
directions, not a guarantee of parallel execution.

The SDK and USB backend are separate dependencies, not the protocol, the
FreeRTOS kernel or the board itself. The diagram is logical: a backend may
come from an SDK or an external library, and may itself depend on the SDK.
The FreeRTOS port and platform integration depend on the selected MCU and
SDK. FreeRTOS provides runtime services across firmware components rather
than being a bus or wire-protocol layer.

The USB interface is a trust boundary: the host can send malformed input, and
access to the interface can cause physical bus activity. The bus pins are a
separate electrical and safety boundary. Peripherals can hold lines, NACK,
stretch clocks or react to even an address-only probe. The adapter cannot infer
that a transaction is harmless from its address or length.

| Boundary or concern | Vendor-neutral contract | Vendor-specific choice |
| --- | --- | --- |
| Host to adapter | The OHBP HID binding, reports, validation, statuses, session and recovery rules are defined by the protocol. HID uses an OHBP vendor-defined usage page; this does not make the protocol specific to one hardware vendor. | USB controller, descriptors' product identity, USB stack, driver integration and physical connector. |
| USB abstraction to backend | The internal boundary preserves the protocol's control stages, report framing, endpoint and session behavior without exposing a particular stack's API to channel logic. | An SDK USB stack or external library, its controller driver, callback model and report-ID conventions. |
| Protocol to bus execution | Requests express the specified complete I²C or SPI operation. Capabilities and limits describe what this adapter supports; unsupported operations are not silently substituted. | MCU, controller, SDK, drivers, GPIO, DMA or software-driven signaling, and the internal execution interface. |
| Channel to shared hardware | Each channel keeps its own protocol state and settings; shared resources are serialized and unsafe shared hardware affects every dependent channel. | Controller allocation, pin multiplexing, arbitration and locking mechanisms, and channel-to-pin mapping. |
| Adapter to peripherals | I²C and SPI bus effects, progress and safe-state behavior follow the protocol and the advertised capabilities. | Electrical design, voltage, pull-ups, chip-select wiring and polarity, target-specific setup and board-level recovery. |
| Internal execution | Deadlines, request ordering, state publication, transport and cleanup outcomes remain externally observable obligations. | FreeRTOS task and interrupt configuration, memory layout, watchdog, and scheduling strategy. The selected MCU requires a compatible FreeRTOS port. |

Vendor freedom is not permission to change wire identifiers, omit mandatory
behavior, advertise unimplemented options, or weaken timing and safe-state
guarantees. OHBP requires no particular MCU, vendor SDK, internal C interface
or operating system; FreeRTOS is a project architecture choice, not a
requirement on independent OHBP adapters.

## Logical responsibilities

| Component | Responsibility |
| --- | --- |
| USB-owner task | Own OHBP USB and session policy, report dispatch and fair response scheduling. Use the USB abstraction to handle control and interrupt reports and lifecycle events without waiting for bus work. |
| USB abstraction | Translate between protocol-facing USB operations and the selected backend, preserving report identity, buffer ownership, control stages, endpoint commit and lifecycle events. Surface backend failures and limitations. |
| USB backend | The selected SDK stack or external USB library and its controller driver implement USB transfers and report hardware and transfer events through the abstraction. |
| Adapter session | Own Device Identity, System Reset, session lifetime and adapter-wide admission. Fence old work and responses when a session ends, and coordinate shared reset and teardown. |
| Channel protocol | Own each channel's INFO snapshot, frame assembly, validation, sequence history, busy state, transport-failure restriction, settings, counters and response storage. Apply the specified validation order before execution. |
| Resource coordination | Reserve controllers and pins, serialize incompatible operations and keep each channel's committed settings isolated. Publish unsafe shared-resource state to every affected channel without allowing stale results to undo it. |
| Channel tasks | Run one FreeRTOS task per channel. Validate and execute its complete requests, coordinate shared resources, enforce the cutoff, collect reliable progress and publish results. Translate validated I²C and SPI commands into the exact bus operation; do not execute arbitrary host frames. |
| Platform and board integration | Bind logical USB and bus operations to the selected SDK and board: controller and pin selection, routing, safe pin states, reset and timing. Board documentation records actual capabilities and safety constraints. |
| Vendor SDK and drivers | Provide MCU-specific controller, GPIO, clock, interrupt and other hardware facilities. Their API and completion behavior are dependencies of the platform integration, not the OHBP wire contract. |
| FreeRTOS runtime and port | Supply scheduling and synchronization for firmware tasks through a port configured for the selected MCU. Task priorities, interrupt rules, memory and timing budgets must support the protocol obligations. |

These are responsibilities, not necessarily separate modules. The channel
tasks provide execution isolation; they do not imply that independent
controllers run in parallel on a single core, or that a driver can always be
stopped. A bus operation must not prevent required Feature handling or cause
another channel to miss its deadline.

### USB abstraction and backend

The USB abstraction is an internal portability boundary, not a new wire
protocol or a requirement to build a USB stack. The USB-owner task supplies
OHBP policy and uses an SDK stack or an external library through this boundary.
The backend and its MCU controller driver may themselves use the vendor SDK.
Choose an existing backend only if it can expose the events and control needed
to implement the [USB HID binding](../reference/openhidbus-protocol.md#usb-hid-binding);
do not claim support when its limitations prevent the contract.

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
  Keep buffers valid for the backend's actual ownership lifetime. A queued
  frame must not be treated as endpoint-committed merely because an API
  accepted it. The boundary must permit duplicate history and busy state to be
  updated at final-frame commitment, before the host can receive that frame;
  a later transfer-completion callback is not that boundary.
- **Lifecycle and failure:** attach, USB reset, configuration and interface
  changes, suspend, resume and disconnect, plus transfer and endpoint errors.
  Events must retain enough ordering and generation information to fence stale
  callbacks and prevent old work from entering a new session. Surface failure
  rather than silently resetting the controller or retrying channel traffic.

Callbacks and event handoff must be bounded and non-blocking with respect to
bus tasks. Coherent Feature snapshots, OUT serviceability and fair IN
scheduling remain responsibilities of the USB-owner task and channel logic,
not properties assumed from a particular library. Verify each backend's
control-stage, endpoint-commit and buffer-lifetime behavior before integration.

### Task ownership and handoff

The target creates one long-lived task for each advertised I²C or SPI channel
and one USB-owner task. Task creation and resource reservation must succeed
before the corresponding channel is advertised; failures must be surfaced,
not presented as a working channel. Each channel has bounded storage for its
assembly, one admitted request, response and state. A task may sleep when it
has no work; the protocol does not require a separate core per task.

- The USB task owns OHBP access to the USB abstraction and endpoints. It
  handles Feature reports and frames, assembles each channel's Output in order,
  and atomically marks the channel busy when a complete request is accepted.
  It records the acceptance time and hands the request to that channel task
  without waiting for bus work. Further Output for a busy channel is dropped
  as required by the protocol.
- Each channel task validates its admitted request in protocol order and
  executes only that channel's commands. It acquires shared resources within
  the remaining budget, applies committed settings, performs the bus operation
  and cleanup, then publishes an immutable response and coherent INFO changes.
  Per-channel handoff does not add another request queue behind the busy gate.
- The USB task alone schedules ready Input frames fairly. At final-frame
  commit, update duplicate history before clearing busy. Keep the committed
  frame stable for USB while the channel accepts a subsequent request; the
  next request must not overwrite data still owned by the transport.
- Cross-task state and counters need short, bounded publication mechanisms.
  USB callbacks must not wait for a channel task, controller lock, DMA or
  cleanup; Feature reads use coherent snapshots and do not wait for bus work.
  Shared-resource coordination must not hold locks across unrelated channel or
  USB work, and must account for priority inversion.

A separate task does not make an unbounded SDK call safe. Use a controller
operation with bounded completion or an abort mechanism that can establish the
required safe state within the cutoff and preparation budget. If that cannot be
demonstrated, do not claim the advertised deadlines or recovery guarantees.
Resource waits, scheduling, validation, execution, cleanup and response
preparation all consume the channel's time budget. Protect shared hardware and
propagate an unsafe condition to every channel that depends on it.

### SDK and FreeRTOS integration

The target keeps OHBP framing, channel state, validation and bus semantics
independent of a particular SDK. The USB abstraction integrates the chosen
USB backend; the platform integration translates bus execution needs into
the selected SDK's operations and reports actual completion, progress and
errors back to the protocol logic. Platform integration owns
board-specific pin routing and safe-state handling; SDK callbacks or interrupts
must not publish stale results after a request or session ends. This is a
responsibility boundary, not a requirement to wrap every SDK call or a claim
that the current firmware already observes the separation.

FreeRTOS is integrated with the selected MCU through its matching port and
configuration. Use its scheduling, synchronization and interrupt-safe
facilities to coordinate USB service, bus execution and shared resources.
Choose priorities, interrupt interactions, storage and waits so control
requests, channel deadlines and cleanup remain bounded. An RTOS tick is not
proof of bus timing or a substitute for a controller's cutoff and cleanup
capabilities. Avoid holding shared locks while waiting for unrelated work.
Whether a driver is synchronous, interrupt-driven or DMA-based remains an
implementation choice subject to the same contract.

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

## Request and response flow

![Target request and response flow for one channel: the host sends Output reports; the USB owner assembles and accepts the request and hands it to the channel task. The task validates and reserves resources, executes a bus transaction, cleans up and publishes a response. The USB owner sends Input frames and clears busy at final-frame commitment, which does not guarantee delivery.](../diagrams/device-request-response.svg)

This illustrates a normal I²C transfer or SPI exchange in the target design;
other commands and failure paths follow the rules described below.

1. The host discovers the interface, reads Device Identity and channel INFO,
   and prepares a channel as required. Feature reads return coherent snapshots;
   they are independent of bus execution and do not initiate bus work.
2. The transport receives channel Output reports. Per-channel assembly checks
   framing, bounded lengths and ordering. An invalid or oversized message is
   handled as specified without crossing into bus execution.
3. After a complete request is accepted, the channel is busy and its task
   validates the message, sequence, channel state, capabilities and limits in the
   [specified order](../reference/openhidbus-protocol.md#checking-a-request).
   Reserve any shared hardware, retaining enough time for execution, cleanup and
   response preparation. Rejection does not start a bus transaction.
4. For a transfer or exchange, execute one I²C transaction or SPI exchange
   with the committed settings. The protocol defines START, repeated START,
   STOP and chip-select boundaries; USB frame boundaries do not split the bus
   operation. A probe is sent only when explicitly requested and supported,
   never as a fallback. Clock, configuration and reset commands follow their
   own execution paths.
5. Stop or complete the operation, establish the applicable safe state, and
   prepare status, reliable progress and response data. Publish the result,
   state and counters coherently before exposing the response. A failed
   operation may have made partial or unknown progress; do not invent bytes or
   imply rollback.
6. Deliver response frames in order and fairly across ready channels. Retain
   response storage and update sequence history through the final IN-frame
   commit. That commit ends the channel's busy period; it does not prove that
   the host received the response.

The [device reference](../reference/openhidbus-device.md#running-a-request)
details publication and counters, and the
[protocol time limits](../reference/openhidbus-protocol.md#time-limits)
distinguish response preparation from USB delivery. `operation_ms` must cover
validation, waiting, execution, cleanup and preparation, with a cutoff that
leaves time for cleanup. Chosen clocks, message limits and contention policies
must make those obligations achievable; nominal bus time alone is insufficient.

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
  session owner coordinates channel initialization before accepting new Output:
  clear old requests, partial messages, responses, sequence history and
  transport-failure restrictions; zero counters; establish the specified
  startup channel states and SPI session defaults; and publish the same new
  session ID in Device Identity and all INFO snapshots. An accepted System
  Reset still prevents channel traffic across intervening session changes.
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

When the adapter cannot process Output in order or deliver a complete response
for a channel, the USB owner and channel protocol mark that channel inhibited
and retain a separate transport-failure restriction until the session ends.
They accept no further Output and send no Input on that channel, while Feature
reads remain available. A channel reset cannot clear the restriction because it
uses the restricted channel path. Follow the
[adapter-side transport failure](../reference/openhidbus-protocol.md#transport-failures)
rules rather than treating every host timeout as proof of this condition.

After an abort, safe state includes an idle controller and DMA with no late
completion, released I²C lines, or stopped SPI clocks and inactive
adapter-controlled selects, as applicable. In SPI three-wire mode, release the
shared data line on completion or failure before preparing the response or
accepting another request. On an SPI abort with an asserted select, stop clocks,
release the select, then restore SCK to idle; follow the separate rule when
automatic select is disabled. See [SPI errors](../reference/openhidbus-protocol.md#spi-errors)
and [three-wire mode](../reference/openhidbus-protocol.md#three-wire-mode).
A released line does not guarantee that an external device has released the
bus. If safety cannot be established after execution begins, inhibit affected
channels and, when a response is required, report `INTERNAL`. External selects
are outside the adapter's control.

Channel reset is an ordered channel command, not a way to interrupt the
current request or flush transport. It keeps the session and restores
committed settings on success. System Reset is an adapter-wide reboot:
acceptance occurs at the control transfer's status stage, after which teardown
and reboot take precedence even across USB reconfiguration. Stop admitting
work, fence old work, detach long enough for the supported host path to notice
removal, and reattach with a new session. Teardown must continue even if bus
cleanup fails. See the
[reset contract](../reference/openhidbus-protocol.md#reset) and
[System Reset](../reference/openhidbus-protocol.md#system-reset-report-0x02).
A reset is not rollback and does not reset peripherals.

Board-specific safety conditions determine whether a channel reset can be
attempted. The host or operator decides on recovery at the permitted boundary;
do not implicitly reset or retry a potentially executed operation. A watchdog
or physical recovery path is a platform decision, not a substitute for the
protocol's accepted reboot and cleanup rules.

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
| USB, session and channels | [`src/app/usb/`](../../firmware/src/app/usb/) contains the descriptor, HID handling, session/channel state, framing and request dispatch. It calls TinyUSB directly rather than through the proposed USB abstraction. One I²C and one SPI channel are advertised. |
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

The existing host-native tests exercise the GPIO probe model and HID output
decoding, and a separate descriptor check inspects the HID descriptor. They do
not establish device conformance, electrical timing or safe recovery. The
[current conformance plan](../reference/openhidbus-conformance.md) describes
scenarios to execute; the [historical corpus](../../tests/conformance/README.md)
is not current-contract evidence. Hardware claims require recorded tests with
the relevant board, target, host and bus instrumentation.

For this architecture, useful validation includes malformed and busy-channel
traffic while another channel executes; adapter-side transport failure with
Feature reads and channel reset attempts; unsafe shared hardware racing with
response and reset publication; and session initialization, unstarted-request
suspend, cutoff and unsafe-cleanup failures. Exercise advertised I²C sentinel
forms and SPI settings, select, three-wire and abort boundaries, plus System
Reset during active work. Use the
[conformance coverage map](../reference/openhidbus-conformance.md#requirement-coverage)
to select the applicable cases. Verify Feature responsiveness and deadline
bounds under contention. For each USB backend, exercise control-stage
acceptance and cancellation, required stalls, report-ID normalization,
endpoint commit versus completion, buffer lifetime and session fencing; then
separately measure USB detach and bus waveforms on each claimed board and host
path. None of these scenarios is evidence until it has actually been run and
recorded.
