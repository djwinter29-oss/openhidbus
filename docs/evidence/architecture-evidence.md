# Architecture implementation evidence

These assignments and run records are separate from the
[target architecture](../design/architecture.md).
The [target acceptance cases](../design/architecture.md#cross-component-acceptance-cases)
are design checks, not results from the runs recorded here.

### Critical requirement and evidence trace

This trace identifies project owners and starting points for verification; it
does not replace the complete conformance map or claim that a scenario passed.
The linked unit tests exercise selected behavior with fakes or models, not
necessarily every variation of the named scenario.

| Requirement | Project owner and planned conformance cases | Existing runnable starting point and remaining evidence |
| --- | --- | --- |
| Framing, per-channel admission and final-frame commitment | Host session and device USB owner; [LC-001, LC-061 and LC-082](../reference/openhidbus-conformance.md#request-lifecycle) | Firmware [channel-buffer tests](../../firmware/tests/protocol/test_channel_buffer.c) exercise framing and commitment; backend endpoint ordering, delayed completion and hardware delivery still need separate tests. |
| Unsafe shared hardware and response/counter publication | Device resource coordinator, channel task and USB owner; [LC-025, LC-027, LC-083 and LC-098](../reference/openhidbus-conformance.md#request-lifecycle) | The target's shared-resource and publication races need an instrumented device harness; a scenario description is not an executable result. |
| Deadlines, suspend and uncertain delivery | Host session and device channel task; [TR-036](../reference/openhidbus-conformance.md#transport) and [US-013](../reference/openhidbus-conformance.md#usb-sessions-and-ownership) | Python [session tests](../../host/python/tests/session/test_channels.py) include fake-backed deadline and write-reconciliation cases. Backend blocked-call, suspend and device scheduling behavior need their own evidence. |
| Session changes and System Reset acceptance | Host session, device session owner and USB backend; [US-026](../reference/openhidbus-conformance.md#usb-sessions-and-ownership), [RC-049, RC-061 and RC-062](../reference/openhidbus-conformance.md#clock-and-recovery) | Python [session tracking tests](../../host/python/tests/session/test_channels_tracking.py) cover selected session failures. The target reset latch, endpoint gates and detach/restart races require device and hardware tests. |
| I²C status and reliable progress | Host I²C channel and device channel task/platform; [I2-024 and I2-040](../reference/openhidbus-conformance.md#i²c) | Firmware [validation](../../firmware/tests/protocol/test_request_validation.c), [probe](../../firmware/tests/drivers/i2c/test_i2c_probe.c) and [transfer](../../firmware/tests/drivers/i2c/test_i2c_transfer.c) tests cover selected preflight, probe and SDK-result handling. Controller failure, physical progress and waveform evidence are separate. |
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
| USB reports, Feature control, framing and discovery | USB backend and session owner; [transport](../reference/openhidbus-conformance.md#transport) and [discovery](../reference/openhidbus-conformance.md#discovery-and-info) | Firmware [descriptor](../../firmware/tests/integration/tinyusb/test_usb_descriptor.py), [Output decoding](../../firmware/tests/integration/tinyusb/test_hid_output.c) and [channel buffers](../../firmware/tests/protocol/test_channel_buffer.c) cover selected shapes. Control-stage stalls, endpoint ordering, malformed traffic and physical USB remain open. |
| Request validation, sequence, state, deadlines and counters | USB owner and channel tasks; [request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle) | Firmware [validation](../../firmware/tests/protocol/test_request_validation.c) and [buffer](../../firmware/tests/protocol/test_channel_buffer.c) tests cover selected paths. Event-time counters, in particular I²C START, blocked drivers, scheduling and transport-failure races remain open. |
| Session identity, suspend, channel and System Reset | Session owner, backend and platform; [USB sessions](../reference/openhidbus-conformance.md#usb-sessions-and-ownership) and [recovery](../reference/openhidbus-conformance.md#clock-and-recovery) | Firmware [session-ID](../../firmware/tests/protocol/test_session_id.c) and [channel-buffer](../../firmware/tests/protocol/test_channel_buffer.c) tests cover ID derivation, generation fencing, transport restriction and suspend budget exclusion. Session persistence across powered restarts, actual status-stage fencing, suspend behavior on hardware and bounded reboot escalation lack device evidence. |
| I²C clock, transfer, probes, progress and optional sentinels | I²C channel and platform; [I²C](../reference/openhidbus-conformance.md#i²c) | Firmware [probe](../../firmware/tests/drivers/i2c/test_i2c_probe.c), [transfer](../../firmware/tests/drivers/i2c/test_i2c_transfer.c) and [validation](../../firmware/tests/protocol/test_request_validation.c) tests cover selected fake-backed results. Actual START, STOP, stretching, abort timing and electrical recovery remain unverified; unsupported sentinel forms are not advertised. |
| SPI clocks, configuration, exchange and abort | SPI channel and platform; [SPI](../reference/openhidbus-conformance.md#spi) | Firmware [clock selection](../../firmware/tests/drivers/spi/test_spi_clock.c), [validation](../../firmware/tests/protocol/test_request_validation.c) and [transfer-result](../../firmware/tests/drivers/spi/test_spi_transfer.c) tests cover selected rates and response shapes. Sampling-edge progress, select timing, controller abort and physical signals remain open; unsupported settings are not advertised. |
| Security, input bounds and counter privacy | USB/channel owners; [security coverage](../reference/openhidbus-conformance.md#requirement-coverage) | Selected malformed requests are exercised by firmware validation tests. Counter privacy, cross-channel isolation, hardware access and deployment controls require separate evidence. |

For a complete device claim, enumerate each applicable scenario and variation
from the conformance map, record its implementation-specific test or gap, and
record non-applicable cases and reasons. Include board, controller, USB backend,
host and instrument details in the run record. Neither this index nor a
scenario description is a passing result.

The [device verification cases](../design/device-architecture.md#verification)
include reset success ordering against an unsafe event, SCK transitions
outside an exchange, suspend power and abort behavior, and stale-byte
prevention for reused transmit buffers. They also cover runtime timing
admission and the distinction between malformed OUT and backend ordering
failure. These cases still need test assignments and evidence for each
applicable board and backend.

#### Host requirement-to-evidence index

This index covers the host-applicable protocol families. A test-file link
means only that related executable tests exist; it does not assert that every
listed scenario or variation passed. The two recorded Python runs below cover
the linked Python files, not .NET, Rust, native USB behavior or a board.

Rust [channel tests](../../host/rust/openhidbus-host/tests/channel.rs) exercise
I²C ready-rate reuse, SPI ceiling changes and observed clock drift, and
interface-wide Output fencing after unexpected state 3, `CLOCK_NOT_SET`, or
observed `Rebooting`. They also distinguish channel-attributable Input from
unidentifiable Input when testing quarantine.
Rust [management tests](../../host/rust/openhidbus-host/tests/session.rs)
exercise discovery restart and malformed INFO isolation, and verify that an
observed reboot cannot authorize another reset on the old handle. These
fake-backed tests do not establish native USB ordering, physical recovery or
timing across suspend.

.NET [management tests](../../host/dotnet/OpenHidBus.Core.Tests/Session/HostSessionTests.cs)
exercise discovery restart and reject a valid status arriving at the original
deadline. [Host session channel tests](../../host/dotnet/OpenHidBus.Core.Tests/Session/HostSessionChannelTests.cs)
cover write fencing after a session change or observed reboot, isolation of
unsolicited Input on an advertised channel, revalidation before Output after an
injected resume, System Reset refusal, acceptance and unknown-acceptance
outcomes, and acceptance or rejection of restart evidence. Management tests
also cover a blocked Feature call returning at its deadline with deferred
reader disposal. [HID report backend tests](../../host/dotnet/OpenHidBus.Core.Tests/Backends/HidSharp/HidReportBackendTests.cs)
use a fake HID device to cover ordered Input delivery, invalid Input length,
Output refusal before start, after failure or while an earlier write is
unresolved, and the System Reset Feature write and removal wait.
[HID session tests](../../host/dotnet/OpenHidBus.Core.Tests/Backends/HidSharp/HidSessionTests.cs)
cover post-reset rediscovery path selection and identity confirmation. These
tests use injected backends or devices; they do not establish native HID
behavior, physical recovery or timing across suspend.

| Host responsibility | Conformance starting point | Runnable coverage and open evidence |
| --- | --- | --- |
| HID discovery, identity, report layout and INFO validation | [Transport and identity](../reference/openhidbus-conformance.md#transport) | Python [identity](../../host/python/tests/test_codecs_identity.py), [adapter information](../../host/python/tests/adapter/test_information.py) and [HID discovery](../../host/python/tests/backends/test_hidapi.py) tests cover selected validation and failures. The [adapter open tests](../../host/python/tests/adapter/test_facade.py) exercise a late final Ready and a shared discovery budget across retries. OS-parsed layouts, endpoint behavior and independent reporting of blocked native calls remain unverified. |
| Framing, sequencing, response correlation and ordering | [Transport](../reference/openhidbus-conformance.md#transport), [request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle) | Python [framing](../../host/python/tests/test_codecs_framing.py) and [session tracking](../../host/python/tests/session/test_channels_tracking.py) tests cover selected vectors and interleaving. Native Output ordering and queue loss remain unverified. |
| Deadlines, suspend, Input loss and failure INFO attempts | [TR-007, TR-036 and TR-052](../reference/openhidbus-conformance.md#transport) | Python [session tests](../../host/python/tests/session/test_channels.py) distinguish channel-local malformed Input from an unidentifiable report and exercise expiry between Output fragments. Native writes, reads and failure INFO reads are synchronous; a blocked call can prevent timely reporting. A safe independent INFO path, actual USB suspend and native queue capacity are not established. |
| Session change, ownership, stale traffic and handover | [USB sessions and ownership](../reference/openhidbus-conformance.md#usb-sessions-and-ownership) | Python [session tracking](../../host/python/tests/session/test_channels_tracking.py) and [adapter information](../../host/python/tests/adapter/test_information.py) tests cover selected changes. Cross-process handover, backend queues and physical reconnect need independent evidence. |
| Channel state, pending checks and channel reset | [Request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle), [clock and recovery](../reference/openhidbus-conformance.md#clock-and-recovery) | Python [session](../../host/python/tests/session/test_channels.py) and [SPI channel](../../host/python/tests/spi/test_host_channel.py) tests cover selected INFO and inhibition behavior. Fake-backed [I²C channel](../../host/python/tests/i2c/test_host_channel.py) and SPI channel tests cover authorized channel reset, its refusal guards, device status and post-reset INFO confirmation; hardware evidence is not recorded. |
| System Reset and adapter identity on return | [Clock and recovery](../reference/openhidbus-conformance.md#clock-and-recovery) | Python does not implement a System Reset write; acceptance, reconfiguration, return identity and old-traffic fencing require separate host/backend evidence. |
| I²C clocks, transfers, sentinels and partial progress | [I²C](../reference/openhidbus-conformance.md#i²c) | Python [transfer codecs](../../host/python/tests/i2c/test_commands_transfer.py) and [I²C channel](../../host/python/tests/i2c/test_host_channel.py) tests cover selected forms, failures and preparation, including distinct seven-bit and ten-bit targets on the wire and capability validation before Output. Physical signaling and progress are outside those fakes. |
| SPI clocks, configuration, exchanges and external selection | [SPI](../reference/openhidbus-conformance.md#spi) | Python [configuration codecs](../../host/python/tests/spi/test_commands_config.py) and [SPI channel](../../host/python/tests/spi/test_host_channel.py) tests cover selected settings and exchanges. External-select coordination and physical edge safety are not established. |
| Counters and privacy of diagnostics | [Requirement coverage](../reference/openhidbus-conformance.md#requirement-coverage) | Python [adapter information](../../host/python/tests/adapter/test_information.py) exercises selected INFO handling, not a cross-binding logging audit. Counter privacy and default-log checks remain to be recorded per implementation. |

For a complete claim, assign each applicable scenario and variation to a
specific executable test or documented gap and use a
[conformance run record](../reference/openhidbus-conformance.md#recording-a-run).
Neither this index nor its grouped test counts is a per-scenario result.

The [target acceptance cases](../design/architecture.md#cross-component-acceptance-cases)
include interface-wide invalid Input, Output fencing on resume, USB reset
takeover from reboot quarantine, transport-failure exclusion from verified
handover, and fresh INFO before caller-directed continuation. They also cover
diagnostic capacity during shared failure, superseded resume validation,
SPI settings verification before external selection, and the race between
adapter-wide reset and external-select preparation. These
variations still need exact test assignments and evidence per host/backend
combination. The partial assignments and recorded runs below do not establish
those variations.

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
| TR-001 | Python [framing](../../host/python/tests/test_codecs_framing.py), .NET [framing](../../host/dotnet/OpenHidBus.Core.Tests/Protocol/FrameTests.cs) and Rust [vector tests](../../host/rust/openhidbus-protocol/tests/v1_vectors.rs) check frame counts and exact headers for 60- and 61-byte messages, then reassemble them. | Assign backend and device cases for both boards. |
| TR-002 | The same three host codec test files exercise a received frame with nonzero unused padding. Firmware [channel-buffer tests](../../firmware/tests/protocol/test_channel_buffer.c) exercise padded request reassembly. | Assign actual backend and endpoint delivery on each claimed host platform and both boards. |
| TR-003, TR-005 | Firmware [channel-buffer tests](../../firmware/tests/protocol/test_channel_buffer.c) exercise skipped, repeated and reversed indices, replacement START and recovery with a new START in a host-native buffer. | Assign discard accounting, full endpoint behavior and both board runs. |
| TR-007 | Python [tracking tests](../../host/python/tests/session/test_channels_tracking.py) reject an unadvertised report ID with two pending channels and check both outcomes and admission restrictions. | Assign late Input, other bindings and each native backend. |
| TR-008, TR-009 | Python [tracking](../../host/python/tests/session/test_channels_tracking.py) checks a reserved frame flag with another active channel; [framing](../../host/python/tests/test_codecs_framing.py) rejects a replacement Input START while reassembling. | Assign the remaining malformed and ordering cases, full dispatcher effects for replacement START, and other bindings/backends. |
| TR-014, TR-024 | Python [tracking tests](../../host/python/tests/session/test_channels_tracking.py) reject a complete unsolicited response, ignore later Input on the failed channel and allow another channel to start. | Assign partial unsolicited frames, active-session transport behavior and other bindings/backends. |
| TR-040, TR-041, TR-045, TR-046 | Python [framing tests](../../host/python/tests/test_codecs_framing.py) exercise report-ID normalization for 63-byte and canonical 64-byte inputs and reject selected invalid lengths and IDs. | Assign actual data and Feature reports on each backend and the remaining invalid shapes. |
| LC-001, LC-061 | The same firmware tests exercise the busy gate and final-frame buffer commitment. | Assign real endpoint commitment, counter publication, delayed completion and next-request deadlines on both boards. |
| I2-010, I2-011 | Firmware [GPIO-probe tests](../../firmware/tests/drivers/i2c/test_i2c_probe.c) model an address NACK and ACK followed by STOP. | Assign complete protocol responses and measured bus behavior for both boards. |
| SP-011 | Firmware [request-validation test](../../firmware/tests/protocol/test_request_validation.c) checks the maximum numeric read count against the advertised limit, including an inhibited channel. | Assign other over-limit cases, complete response and absence of select assertion on both boards. |
| SP-006, SP-028 | Firmware [clock-selection tests](../../firmware/tests/drivers/spi/test_spi_clock.c) compare selected nominal rates with the controller divider space for selected ceilings and source clocks. | Assign reported INFO and clock responses, hardware programming, remaining ceilings and physical measurements on both boards. |
| TR-036, TR-052 | Python [session tests](../../host/python/tests/session/test_channels.py) exercise selected fake-backed deadline and failure handling. | Assign blocked native I/O, safe failure INFO, OS/backend behavior and the remaining variations independently. |
| RC-061 | Firmware [channel-buffer tests](../../firmware/tests/protocol/test_channel_buffer.c) exercise the handoff gate that holds queued work while closed and the generation fence that discards a stale response. | Assign status-stage ordering, bounded cleanup and detach, endpoint fencing and board runs; the host-native gate does not establish reset acceptance fencing. |
| US-013, RC-062 | Target interleavings are listed in [device verification](../design/device-architecture.md#verification). | No device harness or board run is assigned for suspend during resource waiting or stuck-cleanup escalation. |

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
