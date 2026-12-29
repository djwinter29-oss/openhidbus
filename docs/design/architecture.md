# OpenHIDBus architecture

This overview describes the system boundaries and shared design choices, not
an implementation inventory. The [protocol reference](../reference/openhidbus-protocol.md)
owns wire behavior; its current profile covers I²C and SPI. Protocol, host
libraries, CLI and firmware are released together under the
[release policy](../../README.md#release-policy).

![Proposed OHBP architecture: host CLI tools use a language library, which manages the session, codec and HID or direct USB backend. The adapter dispatches complete transactions through its bus layers; responses return through the same stack.](../diagrams/architecture.svg)

## System responsibilities

The [host architecture](host-architecture.md) describes language libraries,
their shared session and optional CLI frontends. A library validates and
coordinates operations using a HID or direct USB backend; a CLI calls the
library rather than implementing a separate protocol stack.

The [device architecture](device-architecture.md) describes the target
adapter's USB, channel, resource and platform responsibilities, and maps the
current Pico firmware separately. An adapter implements the protocol, not a
particular MCU, SDK or operating system.

One HID interface carries Feature reports for identity, reset and channel
information, and interrupt reports for channel requests and responses. Report
IDs identify channels; each channel has independent request state. Independent
channels may execute concurrently, while shared hardware can require
serialization. See the [report allocation](../reference/openhidbus-protocol.md#report-ids)
and the host and device designs for ownership and scheduling.

The USB interface and bus pins are trust and physical-safety boundaries.
Access can cause bus activity or reboot; identifiers do not authenticate a
device. The user or deployment is responsible for exclusive interface access
and board-specific safety. Neither a reset nor a reopened handle proves that
old host-buffered traffic is absent.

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
| [Channel reset](../reference/openhidbus-protocol.md#channel-reset) and [System Reset](../reference/openhidbus-protocol.md#system-reset-report-0x02) | [Reset safety and outcomes](host-architecture.md#session-and-adapter-information) | [Reset and safe state](device-architecture.md#failures-reset-and-safe-state) |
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

Every report is 64 bytes. A channel-data report uses four bytes for its frame
header, leaving at most 60 message bytes per report. Each message has a
10-byte common header. Therefore, a one-frame I²C request carries up to 50
message-data bytes, while a one-frame SPI request carries up to 49 write-data
bytes because it also carries `fill`. The
[protocol reference](../reference/openhidbus-protocol.md#frames) defines the
frame and message limits.

## Portability boundaries

The host and device designs distinguish targets from current implementations.
Backend behavior, OS support and board timing need separate evidence for each
claimed combination; a fake or a build does not prove hardware conformance.
The [conformance plan](../reference/openhidbus-conformance.md) describes
scenarios, while the [fixture documentation](../../tests/conformance/README.md)
distinguishes current vectors from historical evidence. Independent
implementations and reviewed expectations help detect shared assumptions.
