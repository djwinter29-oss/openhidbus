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

The host and adapter share protocol boundaries, not necessarily source code.
The linked protocol sections define the wire; the table below shows who owns
each boundary.

| Layer | Shared design responsibility |
| --- | --- |
| [HID binding](../reference/openhidbus-protocol.md#usb-hid-binding) | Backends preserve report identity, length, endpoint direction and control-transfer outcomes. Feature handling stays separate from channel-data I/O. |
| [Frame stream](../reference/openhidbus-protocol.md#frames) | The host session and adapter USB owner manage framing and bounded reassembly per channel and direction. |
| [Messages](../reference/openhidbus-protocol.md#messages) | Channel logic validates complete messages and applies I²C or SPI semantics. Frame boundaries do not split bus transactions. |
| Session and channel | Host and adapter keep independent per-channel state while sharing the HID endpoints. Channels can progress concurrently within shared hardware and transport limits. |

### Channel command streams

Each advertised channel has one bidirectional command stream: the host sends
requests on its data report ID and receives responses on that same ID. INFO
is a separate Feature snapshot. The host channel selects an operation and
checks capabilities; the session frames, orders and correlates it. The device
USB owner reassembles the request, and the channel owner validates it, executes
it if admitted and prepares the response.

| Stream command | Purpose and boundary |
| --- | --- |
| I²C `0x20` transfer | One write, read, combined write-read, explicit probe or count-prefixed read; the latter forms are capability-gated. A combined transfer remains one bus transaction. |
| I²C `0x21` clock; `0x22` reset | Set the exact nominal clock or recover one channel. After `OK`, the host checks fresh INFO before another request. |
| SPI `0x40` exchange | One exchange carries its select, mode, order, duplex choice and fill. The bus operation is not split at frame boundaries; the host checks settings and board safety first. |
| SPI `0x41` clock; `0x42` reset; `0x43` configuration | Select a clock at or below the requested ceiling, recover a channel, or atomically replace its SPI configuration. After `OK`, the host checks fresh INFO before another request. |

For example, an I²C write-read is encoded once, fragmented as needed,
reassembled and executed with a repeated START; its response returns reliable
progress and data. A count-prefixed read or read-direction probe uses the
specified sentinel form, not a larger numeric allocation or an ordinary empty
transfer. An SPI exchange similarly carries one fill byte and its write data;
the device returns the reliable requested prefix. In both streams, a rejected
request, a bus failure with partial progress and a missing response are
different outcomes. The host validates the command-specific response before
exposing a result; an unanswered request remains completion unknown.

See the authoritative [I²C transfer](../reference/openhidbus-protocol.md#i²c-transfer),
[SPI exchange](../reference/openhidbus-protocol.md#spi-exchange) and
[message and command rules](../reference/openhidbus-protocol.md#messages) for
encodings, applicable statuses and exceptional forms.

### Flow and failure boundaries

The host validates discovery and channel capabilities and registers the
request before sending Output. The adapter prepares any required response
after execution and cleanup, if execution took place. The host validates the
response against the outstanding request. Feature reads are snapshots, not
proof that the channel is idle.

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

### Critical requirement and evidence trace

This trace identifies project owners and starting points for verification; it
does not replace the complete conformance map or claim that a scenario passed.
The linked unit tests exercise selected behavior with fakes or models, not
necessarily every variation of the named scenario.

| Requirement | Project owner and planned conformance cases | Existing runnable starting point and remaining evidence |
| --- | --- | --- |
| Framing, per-channel admission and final-frame commitment | Host session and device USB owner; [LC-001, LC-061 and LC-082](../reference/openhidbus-conformance.md#request-lifecycle) | Firmware [channel-buffer tests](../../firmware/tests/test_channel_buffer.c) exercise framing and commitment; backend endpoint ordering, delayed completion and hardware delivery still need separate tests. |
| Unsafe shared hardware and response/counter publication | Device resource coordinator, channel task and USB owner; [LC-025, LC-027, LC-083 and LC-098](../reference/openhidbus-conformance.md#request-lifecycle) | The target's shared-resource and publication races need an instrumented device harness; a scenario description is not an executable result. |
| Deadlines, suspend and uncertain delivery | Host session and device channel task; [TR-036](../reference/openhidbus-conformance.md#transport) and [US-013](../reference/openhidbus-conformance.md#usb-sessions-and-ownership) | Python [session tests](../../host/python/tests/session/test_channels.py) include fake-backed deadline and write-reconciliation cases. Backend blocked-call, suspend and device scheduling behavior need their own evidence. |
| Session changes and System Reset acceptance | Host session, device session owner and USB backend; [US-026](../reference/openhidbus-conformance.md#usb-sessions-and-ownership), [RC-049, RC-061 and RC-062](../reference/openhidbus-conformance.md#clock-and-recovery) | Python [session tracking tests](../../host/python/tests/session/test_channels_tracking.py) cover selected session failures. The target reset latch, endpoint gates and detach/restart races require device and hardware tests. |
| I²C status and reliable progress | Host I²C channel and device channel task/platform; [I2-024 and I2-040](../reference/openhidbus-conformance.md#i²c) | Firmware [validation](../../firmware/tests/test_request_validation.c), [probe](../../firmware/tests/test_i2c_probe.c) and [transfer](../../firmware/tests/test_i2c_transfer.c) tests cover selected preflight, probe and SDK-result handling. Controller failure, physical progress and waveform evidence are separate. |
| SPI settings, select and abort timing | Host SPI channel and coordinator; device channel task/platform; [SP-051 and SP-061](../reference/openhidbus-conformance.md#spi) | Python [SPI channel tests](../../host/python/tests/spi/test_host_channel.py) cover selected settings and request behavior. Select levels, clock edges and abort cleanup require instrumented board traces. |

For each claim, record the exact revision, implementation, backend, board,
scenario variations, result and omissions using the
[run-record requirements](../reference/openhidbus-conformance.md#recording-a-run).
A host-native test or a successful build does not establish backend, device or
hardware conformance. The [historical corpus](../../tests/conformance/README.md)
is not evidence for the current contract.

#### Device requirement-to-evidence index

The [conformance coverage map](../reference/openhidbus-conformance.md#requirement-coverage)
lists the scenarios for every protocol section. The following assigns each
device-applicable family to an owner and identifies starting points and gaps.
A linked test is not a result for every scenario in that family.

| Requirement family | Target owner and scenario families | Current executable starting point and remaining evidence |
| --- | --- | --- |
| USB reports, Feature control, framing and discovery | USB backend and session owner; [transport](../reference/openhidbus-conformance.md#transport) and [discovery](../reference/openhidbus-conformance.md#discovery-and-info) | Firmware [descriptor](../../firmware/tests/test_usb_descriptor.py), [Output decoding](../../firmware/tests/test_hid_output.c) and [channel buffers](../../firmware/tests/test_channel_buffer.c) cover selected shapes. Control-stage stalls, endpoint ordering, malformed traffic and physical USB remain open. |
| Request validation, sequence, state, deadlines and counters | USB owner and channel tasks; [request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle) | Firmware [validation](../../firmware/tests/test_request_validation.c) and [buffer](../../firmware/tests/test_channel_buffer.c) tests cover selected paths. Event-time counters, in particular I²C START, blocked drivers, scheduling and transport-failure races remain open. |
| Session identity, suspend, channel and System Reset | Session owner, backend and platform; [USB sessions](../reference/openhidbus-conformance.md#usb-sessions-and-ownership) and [recovery](../reference/openhidbus-conformance.md#clock-and-recovery) | Session persistence across powered restarts, actual status-stage fencing, suspend preservation and bounded reboot escalation lack current device evidence. |
| I²C clock, transfer, probes, progress and optional sentinels | I²C channel and platform; [I²C](../reference/openhidbus-conformance.md#i²c) | Firmware [probe](../../firmware/tests/test_i2c_probe.c), [transfer](../../firmware/tests/test_i2c_transfer.c) and [validation](../../firmware/tests/test_request_validation.c) tests cover selected fake-backed results. Actual START, STOP, stretching, abort timing and electrical recovery remain unverified; unsupported sentinel forms are not advertised. |
| SPI clocks, configuration, exchange and abort | SPI channel and platform; [SPI](../reference/openhidbus-conformance.md#spi) | Firmware [clock selection](../../firmware/tests/test_spi_clock.c), [validation](../../firmware/tests/test_request_validation.c) and [transfer-result](../../firmware/tests/test_spi_transfer.c) tests cover selected rates and response shapes. Sampling-edge progress, select timing, controller abort and physical signals remain open; unsupported settings are not advertised. |
| Security, input bounds and counter privacy | USB/channel owners; [security coverage](../reference/openhidbus-conformance.md#requirement-coverage) | Selected malformed requests are exercised by firmware validation tests. Counter privacy, cross-channel isolation, hardware access and deployment controls require separate evidence. |

For a complete device claim, enumerate each applicable scenario and variation
from the conformance map, record its implementation-specific test or gap, and
record non-applicable cases and reasons. Include board, controller, USB backend,
host and instrument details in the run record. Neither this index nor a
scenario description is a passing result.

#### Host requirement-to-evidence index

This index covers the host-applicable protocol families. A test-file link
means only that related executable tests exist; it does not assert that every
listed scenario or variation passed. The two recorded Python runs below cover
the linked Python files, not .NET, Rust, native USB behavior or a board.

| Host responsibility | Conformance starting point | Runnable coverage and open evidence |
| --- | --- | --- |
| HID discovery, identity, report layout and INFO validation | [Transport and identity](../reference/openhidbus-conformance.md#transport) | Python [identity](../../host/python/tests/test_codecs_identity.py), [adapter information](../../host/python/tests/adapter/test_information.py) and [HID discovery](../../host/python/tests/backends/test_hidapi.py) tests cover selected validation and failures. OS-parsed layouts and endpoint behavior remain backend-specific. |
| Framing, sequencing, response correlation and ordering | [Transport](../reference/openhidbus-conformance.md#transport), [request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle) | Python [framing](../../host/python/tests/test_codecs_framing.py) and [session tracking](../../host/python/tests/session/test_channels_tracking.py) tests cover selected vectors and interleaving. Native Output ordering and queue loss remain unverified. |
| Deadlines, suspend, Input loss and failure INFO attempts | [TR-036 and TR-052](../reference/openhidbus-conformance.md#transport) | Python [session tests](../../host/python/tests/session/test_channels.py) cover selected fake deadlines and failures. Native writes, reads and failure INFO reads are synchronous; a blocked call can prevent timely reporting. A safe independent INFO path, actual USB suspend and native queue capacity are not established. |
| Session change, ownership, stale traffic and handover | [USB sessions and ownership](../reference/openhidbus-conformance.md#usb-sessions-and-ownership) | Python [session tracking](../../host/python/tests/session/test_channels_tracking.py) and [adapter information](../../host/python/tests/adapter/test_information.py) tests cover selected changes. Cross-process handover, backend queues and physical reconnect need independent evidence. |
| Channel state, pending checks and channel reset | [Request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle), [clock and recovery](../reference/openhidbus-conformance.md#clock-and-recovery) | Python [session](../../host/python/tests/session/test_channels.py) and [SPI channel](../../host/python/tests/spi/test_host_channel.py) tests cover selected INFO and inhibition behavior. Python channel reset and its post-reset checks are not implemented. |
| System Reset and adapter identity on return | [Clock and recovery](../reference/openhidbus-conformance.md#clock-and-recovery) | Python does not implement a System Reset write; acceptance, reconfiguration, return identity and old-traffic fencing require separate host/backend evidence. |
| I²C clocks, transfers, sentinels and partial progress | [I²C](../reference/openhidbus-conformance.md#i²c) | Python [transfer codecs](../../host/python/tests/i2c/test_commands_transfer.py) and [I²C channel](../../host/python/tests/i2c/test_host_channel.py) tests cover selected forms, failures and preparation. Physical bus progress is outside those fakes. |
| SPI clocks, configuration, exchanges and external selection | [SPI](../reference/openhidbus-conformance.md#spi) | Python [configuration codecs](../../host/python/tests/spi/test_commands_config.py) and [SPI channel](../../host/python/tests/spi/test_host_channel.py) tests cover selected settings and exchanges. External-select coordination and physical edge safety are not established. |
| Counters and privacy of diagnostics | [Requirement coverage](../reference/openhidbus-conformance.md#requirement-coverage) | Python [adapter information](../../host/python/tests/adapter/test_information.py) exercises selected INFO handling, not a cross-binding logging audit. Counter privacy and default-log checks remain to be recorded per implementation. |

For a complete claim, assign each applicable scenario and variation to a
specific executable test or documented gap and use a
[conformance run record](../reference/openhidbus-conformance.md#recording-a-run).
Neither this index nor its grouped test counts is a per-scenario result.

#### Scenario assignment and open gaps

The [scenario tables](../reference/openhidbus-conformance.md#scenarios) are the
complete ID inventory. For **every** listed ID and variation, the assignment
is **untriaged** for each Python, .NET and Rust host/backend combination and
for each Pico and Pico 2 firmware/fixture combination, except for the partial
assignments below. Untriaged means applicability and coverage have not been
established; it is not a pass, failure or non-applicability decision. This
default also applies to newly added scenarios until explicitly assessed.

| Scenario | Partial executable assignment | Remaining assignment |
| --- | --- | --- |
| TR-001 | Python [framing](../../host/python/tests/test_codecs_framing.py), .NET [framing](../../host/dotnet/tests/OpenHidBus.Protocol.Tests/V1FrameTests.cs) and Rust [vector tests](../../host/rust/openhidbus-protocol/tests/v1_vectors.rs) check frame counts and exact headers for 60- and 61-byte messages, then reassemble them. | Assign backend and device cases for both boards. |
| TR-002 | The same three host codec test files exercise a received frame with nonzero unused padding. Firmware [channel-buffer tests](../../firmware/tests/test_channel_buffer.c) exercise padded request reassembly. | Assign actual backend and endpoint delivery on each claimed host platform and both boards. |
| TR-003, TR-005 | Firmware [channel-buffer tests](../../firmware/tests/test_channel_buffer.c) exercise skipped, repeated and reversed indices, replacement START and recovery with a new START in a host-native buffer. | Assign discard accounting, full endpoint behavior and both board runs. |
| TR-007 | Python [tracking tests](../../host/python/tests/session/test_channels_tracking.py) reject an unadvertised report ID with two pending channels and check both outcomes and admission restrictions. | Assign late Input, other bindings and each native backend. |
| TR-008, TR-009 | Python [tracking](../../host/python/tests/session/test_channels_tracking.py) checks a reserved frame flag with another active channel; [framing](../../host/python/tests/test_codecs_framing.py) rejects a replacement Input START while reassembling. | Assign the remaining malformed and ordering cases, full dispatcher effects for replacement START, and other bindings/backends. |
| TR-014, TR-024 | Python [tracking tests](../../host/python/tests/session/test_channels_tracking.py) reject a complete unsolicited response, ignore later Input on the failed channel and allow another channel to start. | Assign partial unsolicited frames, active-session transport behavior and other bindings/backends. |
| TR-040, TR-041, TR-045, TR-046 | Python [framing tests](../../host/python/tests/test_codecs_framing.py) exercise report-ID normalization for 63-byte and canonical 64-byte inputs and reject selected invalid lengths and IDs. | Assign actual data and Feature reports on each backend and the remaining invalid shapes. |
| LC-001, LC-061 | The same firmware tests exercise the busy gate and final-frame buffer commitment. | Assign real endpoint commitment, counter publication, delayed completion and next-request deadlines on both boards. |
| I2-010, I2-011 | Firmware [GPIO-probe tests](../../firmware/tests/test_i2c_probe.c) model an address NACK and ACK followed by STOP. | Assign complete protocol responses and measured bus behavior for both boards. |
| SP-011 | Firmware [request-validation test](../../firmware/tests/test_request_validation.c) checks the maximum numeric read count against the advertised limit, including an inhibited channel. | Assign other over-limit cases, complete response and absence of select assertion on both boards. |
| SP-006, SP-028 | Firmware [clock-selection tests](../../firmware/tests/test_spi_clock.c) compare selected nominal rates with the controller divider space for selected ceilings and source clocks. | Assign reported INFO and clock responses, hardware programming, remaining ceilings and physical measurements on both boards. |
| TR-036, TR-052 | Python [session tests](../../host/python/tests/session/test_channels.py) exercise selected fake-backed deadline and failure handling. | Assign blocked native I/O, safe failure INFO, OS/backend behavior and the remaining variations independently. |
| RC-061 | Firmware [channel-buffer tests](../../firmware/tests/test_channel_buffer.c) exercise the gate that stops dispatch of queued work after the reboot flag is set. | Assign status-stage ordering, in-flight work, endpoint fencing and board runs; the gate alone does not establish reset acceptance fencing. |
| US-013, RC-062 | Target interleavings are listed in [device verification](device-architecture.md#verification). | No device harness or board run is assigned for suspend during resource waiting or stuck-cleanup escalation. |

These are test **assignments**, not recorded results. A partial assignment does
not cover unlisted variations or other implementations. For each completed
assignment, record the exact test, implementation, backend or board, result
and omissions; mark a case not applicable only with a specific reason. Do not
replace a missing hardware result with a host-native pass.

**Recorded partial host check (2026-12-29 UTC):** On Linux, Python 3.14.4 and
pytest 9.0.2, at repository commit
`6f9be57e2ece6d9edf4765f3f6cc68f1fc876a31` with the host Python source,
tests and project configuration unchanged, run from `host/python`:

```sh
python3 -m pytest -q tests/session/test_channels.py tests/session/test_channels_tracking.py tests/i2c/test_host_channel.py tests/spi/test_host_channel.py
```

Result: 263 passed. These host tests use controlled backends and do not establish
complete conformance scenarios, a blocked native call's finite return, USB
suspend, device reset races, controller progress, or board behavior. No device,
USB backend or physical board was exercised by this run.

**Additional partial host check (2026-12-29 UTC):** In the same environment and
with the same unchanged Python source, tests and project configuration, run
from `host/python`:

```sh
python3 -m pytest -q tests/test_codecs_framing.py tests/test_codecs_identity.py tests/i2c/test_commands_transfer.py tests/spi/test_commands_config.py tests/adapter/test_information.py tests/backends/test_hidapi.py
```

Result: 125 passed. These are vector and fake-backed checks only; the same
backend, platform and hardware omissions apply.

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
