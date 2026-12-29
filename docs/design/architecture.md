# OpenHIDBus architecture

This overview describes the system boundaries and shared design choices, not
an implementation inventory. The [protocol reference](../reference/openhidbus-protocol.md)
owns wire behavior; its current profile covers I²C and SPI. Protocol, host
libraries, CLI and firmware are released together under the
[release policy](../../README.md#release-policy).

![Proposed OHBP architecture: host CLI tools use a language library, which manages the session, codec and HID or direct USB backend. The adapter dispatches complete transactions through its bus layers; responses return through the same stack.](../diagrams/architecture-system.svg)

## System responsibilities

The [host architecture](host-architecture.md) describes language libraries,
their shared session and optional CLI frontends. A library validates and
coordinates operations using a HID or direct USB backend; a CLI calls the
library rather than implementing a separate protocol stack.

The [device architecture](device-architecture.md) describes the target
adapter's USB, channel, resource and platform responsibilities, and maps the
current Pico firmware separately. An adapter implements the protocol, not a
particular MCU, SDK or operating system.

The USB interface and bus pins are trust and physical-safety boundaries.
Access can cause bus activity or reboot; identifiers do not authenticate a
device. The user or deployment is responsible for exclusive interface access
and board-specific safety. Neither a reset nor a reopened handle proves that
old host-buffered traffic is absent.

## Shared HID and message-stream design

The host and adapter implement the same protocol boundaries, not necessarily
the same source code. The [protocol reference](../reference/openhidbus-protocol.md)
defines the wire; the designs on each side assign ownership of these
responsibilities without changing it.

| Layer | Shared design responsibility |
| --- | --- |
| HID binding | One interface carries Feature reports on the control endpoint and channel data on interrupt OUT and IN. Feature reports provide identity, channel INFO and System Reset; they do not pass through the message stream. Report IDs identify channels. Backends preserve report identity, length, endpoint direction and control-transfer outcomes. |
| Frame stream | Each channel-data report carries a frame. Senders fragment complete messages; receivers validate and reassemble them independently per channel and direction, within the advertised message limit. START, END and fragment indices establish message boundaries and order. Frames from different channels may interleave. |
| Messages | A common header carries sequence, command, status, counts and target; command-specific data follows. Channel logic validates a complete message and applies I²C or SPI semantics. A frame boundary does not create a bus transaction boundary. |
| Session and channel | Host and adapter maintain independent per-channel state while sharing the HID endpoints. The host tracks requests and correlates responses; the adapter admits and executes requests and returns results. Independent channels can progress concurrently, subject to shared hardware and transport limits. |

![A sender fragments a complete message into channel-data HID reports; the receiver validates and reassembles them. Output travels from host to adapter and Input from adapter to host.](../diagrams/shared-hid-message-flow.svg)

Every report is 64 bytes. A channel-data report uses four bytes for its frame
header, leaving at most 60 message bytes per report. Each message has a
10-byte common header. A one-frame I²C request therefore carries up to 50
message-data bytes; a one-frame SPI request carries up to 49 write-data bytes
because it also carries `fill`. The protocol defines the exact
[report binding](../reference/openhidbus-protocol.md#usb-hid-binding),
[frame](../reference/openhidbus-protocol.md#frames) and
[message](../reference/openhidbus-protocol.md#messages) rules.

### Flow and failure boundaries

The host validates discovery and channel capabilities, registers a request and
sends its frames in order. The adapter reassembles and validates the complete
request, then rejects it or executes it as specified. Where a response is
required, the adapter prepares it after any execution and cleanup and sends its
frames; the host reassembles and validates them against the outstanding
request. Feature reads remain separate snapshots, not proof that the channel
is idle.

Validation is directional: the adapter handles invalid Output according to the
[frame rules](../reference/openhidbus-protocol.md#invalid-frames), while
invalid or unexpected Input is a host transport failure, subject to the
[late-Input rules](../reference/openhidbus-host.md#handling-failures). A missing
response does not prove that bus work failed or never ran. Preserve unknown
completion and reliable progress; do not automatically replay an operation or
reset the adapter. Session changes fence device-side work and stream state but
do not exclude old host-buffered traffic. Suspend and deadlines follow the
[protocol lifecycle](../reference/openhidbus-protocol.md#sessions-and-channel-state).

The [host design](host-architecture.md#host-session-and-channel-lifetime)
describes request tracking, END handoff and recovery; the
[device design](device-architecture.md#request-and-response-flow) describes
assembly, execution, response commitment and USB ownership.

## Protocol coverage

This map locates architecture responsibilities, not wire definitions or
evidence of conformance. The protocol and its independent host and device
references govern the details; the
[conformance coverage map](../reference/openhidbus-conformance.md#requirement-coverage)
maps requirements to test scenarios.

| Protocol area | Host design | Device design |
| --- | --- | --- |
| [USB binding, reports and descriptors](../reference/openhidbus-protocol.md#usb-hid-binding) | [Layers and backend](host-architecture.md#layers) | [USB abstraction](device-architecture.md#usb-abstraction-and-backend) |
| [Identity and discovery](../reference/openhidbus-protocol.md#device-identity-report-0x01), including INFO | [Opening and information](host-architecture.md#session-and-adapter-information) | [Session ownership](device-architecture.md#state-concurrency-and-lifecycle) |
| [Frames](../reference/openhidbus-protocol.md#frames) and [messages](../reference/openhidbus-protocol.md#messages) | [Request and response flow](host-architecture.md#request-and-response-flow) | [Request and response flow](device-architecture.md#request-and-response-flow) |
| [Requests, statuses, sequences, deadlines and transport failures](../reference/openhidbus-protocol.md#requests-and-responses) | [Request flow and failures](host-architecture.md#host-session-and-channel-lifetime) | [Task handoff](device-architecture.md#task-ownership-and-handoff) and [failures](device-architecture.md#failures-reset-and-safe-state) |
| [Sessions, channel state, shared hardware and suspend](../reference/openhidbus-protocol.md#sessions-and-channel-state) | [Opening and ownership](host-architecture.md#opening-and-ownership) and [backend evidence](host-architecture.md#backend-capability-and-evidence) | [State, concurrency and lifecycle](device-architecture.md#state-concurrency-and-lifecycle) |
| [Counters](../reference/openhidbus-protocol.md#counters) | [Adapter information](host-architecture.md#session-and-adapter-information) | [Task handoff](device-architecture.md#task-ownership-and-handoff) and [observability](device-architecture.md#security-observability-and-deployment) |
| [Channel reset](../reference/openhidbus-protocol.md#channel-reset) and [System Reset](../reference/openhidbus-protocol.md#system-reset-report-0x02) | [Channel restrictions](host-architecture.md#channel-reset-and-restrictions) and [adapter reset](host-architecture.md#session-and-adapter-information) | [Reset and safe state](device-architecture.md#failures-reset-and-safe-state) |
| [I²C INFO, clock and transfers](../reference/openhidbus-protocol.md#i²c), including probes and count-prefixed reads | [I²C channel](host-architecture.md#i2c-channel) | [Bus capability boundaries](device-architecture.md#bus-capability-boundaries) |
| [SPI INFO, configuration, clock and exchanges](../reference/openhidbus-protocol.md#spi), including select, three-wire and delays | [SPI channel](host-architecture.md#spi-channel) | [Bus capability boundaries](device-architecture.md#bus-capability-boundaries) and [safe state](device-architecture.md#bus-abort-and-safe-state) |
| [Security](../reference/openhidbus-protocol.md#security) | [Ownership](host-architecture.md#opening-and-ownership) and [errors](host-architecture.md#errors-and-recovery) | [Security and observability](device-architecture.md#security-observability-and-deployment) |

## Example lifetime

For a register read, the host obtains ownership, validates the adapter and
channel, applies its history policy and prepares the clock when required. It
checks combined-transfer support and limits, then sends a request that may span
several Output reports. The device reassembles and validates it before one
combined bus transaction; USB frames do not create extra START or STOP
boundaries. The response may also span reports. A lost response leaves
completion unknown; even a read may have consumed peripheral data and must not
be automatically replayed.

## Design choices and costs

| Choice | Trade-off |
| --- | --- |
| Channel settings | A shared channel clock avoids redundant changes, but alternating rates costs command round trips. SPI mode and selection remain per exchange. |
| One HID interface | Report IDs identify up to 16 channels per family without interface mapping. Channels share endpoints, and exclusive open cannot isolate one channel. |
| Per-channel INFO and one request | Snapshots expose capabilities and state; one outstanding request bounds state and simplifies ordering while independent channels can progress. |
| Store before dispatch | Complete-message buffering decouples USB framing from bus transactions but costs RAM proportional to advertised limits. |
| Numbered fixed-size reports | Explicit framing adds overhead but permits messages larger than one report. |
| Last-sequence rejection | Small duplicate-tracking state does not provide exactly-once delivery; lost outcomes still require caller judgement. |

## Portability boundaries

The host and device designs distinguish targets from current implementations.
Backend behavior, OS support and board timing need separate evidence for each
claimed combination; a fake or a build does not prove hardware conformance.
The [conformance plan](../reference/openhidbus-conformance.md) describes
scenarios, while the [fixture documentation](../../tests/conformance/README.md)
distinguishes current vectors from historical evidence. Independent
implementations and reviewed expectations help detect shared assumptions.
