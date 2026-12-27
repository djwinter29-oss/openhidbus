# OHBP v1 conformance plan

This informative plan maps [v1 requirements](openhidbus-protocol.md) to scenarios
and explains test construction and reporting. The protocol governs any conflict.

This catalogue is not an approved executable suite. For conformance evidence,
complete [case construction and independent review](#writing-a-test-case), then
[record required results](#recording-a-run) for the claimed
[profile](#what-a-result-shows).

## Contents

- [I2C sentinel coverage](#i2c-sentinel-coverage)
- [What a result shows](#what-a-result-shows)
- [Writing a test case](#writing-a-test-case)
- [Recording a run](#recording-a-run)
- [Requirement coverage](#requirement-coverage)
- [Report and message examples](#report-and-message-examples)
- [Scenarios](#scenarios)

## I2C sentinel coverage

| Area | Scenario IDs |
| --- | --- |
| Discovery and INFO | DI-002 to DI-007, DI-014 to DI-016, I2-042 |
| Request forms, features and validation precedence | I2-035, I2-043 to I2-049 |
| Count values, transaction boundaries and cleanup | I2-043, I2-050 to I2-053 |
| Response lengths, partial results and invalid responses | I2-050 to I2-056, I2-069, I2-070 |
| Timing, framing and suspend | I2-057 to I2-060 |
| Read-direction probes and explicit caller intent | I2-045 to I2-048, I2-061 to I2-063 |
| State, counters and shared hardware | I2-064 to I2-066, I2-069 |
| Unknown completion and recovery limits | I2-067, I2-068 |

These are planned scenarios, not executable tests or conformance evidence.
Sentinel claims need future fixture, host, device and integrated coverage.
Scenarios include wire and host-backend behavior; internal design belongs in
the [host](openhidbus-host.md) and [device](openhidbus-device.md) guides.

## What a result shows

Each profile supports a different claim:

| Profile | What runs | What a full pass shows |
| --- | --- | --- |
| `wire` | Exact bytes and state changes, using a fake peer | The implementation matches the tested v1 vectors. Says nothing about an OS or a physical bus |
| `host` | Host cases on a named operating system and backend | That host passed the tested cases on that backend |
| `device` | Device cases on named firmware and a named controller, with bus traces | That firmware passed the tested cases on that controller |
| `integrated` | Host and device together, with USB and bus traces | That exact combination passed the tested end-to-end cases |

Claim a profile only after every required case in an approved suite passes;
otherwise list the cases run. USB-reset recovery claims name OS/backend.
System Reset removal claims also name controller/hubs and the removal observation.

Tests derived only from the implementation under test are not independent
evidence. Have someone else write or review the expected results.

## Writing a test case

| Field | Content |
| --- | --- |
| `id` | The scenario ID below. When a scenario combines several checks, add a suffix for each, such as `SP-019.0` to `SP-019.3` |
| `requirements` | Links to the protocol sections being tested |
| `side` | The side under test: `host`, `device` or `both` |
| `profiles` | For each of the four profiles, `required` or `not_applicable`. Give a reason for each `not_applicable` |
| `capabilities` | Required features, board characteristics and implementation characteristics, plus advertised numeric limits. Examples: ten-bit addressing, `max_write >= 51`, or shared hardware. Empty if none |
| `preconditions` | Session, channel state, INFO, previous `seq`, counters and test setup |
| `stimulus` | The reports, control transfers, bus events or timing events applied, in order |
| `expected` | The reports, stalls, discards, final state, counters and bus activity that must follow, and any activity that must not |
| `window` | How long to watch, and the event that starts the clock. Always finite, even where the protocol says “eventually” |
| `reviewed_by` | Who checked the expected result, and against which protocol Git tag or commit |

For unbounded eventual delivery, record window, conditions and delivery time.
A finite-window pass is evidence, not universal proof; no delivery by its end
is inconclusive, not by itself a protocol failure. A justified implementation
bound may be tested and reported separately.

**Applicability.** Run required cases on a channel meeting all capability
conditions together. If none qualifies, record `not_applicable` and validated
INFO for every candidate; missing/invalid INFO cannot justify exemption.
Configure fake INFO to meet the case's requirements.

Fixed board/firmware characteristics absent from INFO can justify exemption,
such as no shared hardware or always-known write progress; record evidence.
Failure to produce a condition or stimulus is `skip`, not exemption.
Insufficient observations are `inconclusive`. Both block the profile claim.

**Recording bytes.** Record all 64 bytes of valid reports, including ID.
Record malformed reports exactly as delivered, without padding/truncation.
If the backend separates ID/data, record both separately. Include control
setup packets.

**Assignments by family.** Check each case against these:

| Family | Side | Profiles |
| --- | --- | --- |
| `TR` | Set for each case | `wire`, plus `host` or `device` to match the side |
| `LC` | Set for each case | `wire`, plus `host` or `device` to match the side; `integrated` for applicable shared-hardware, state, counter, timing and failure cases |
| `DI` | Host, except `DI-001` and `DI-010`, which test the device | `wire`, plus `host` or `device` to match the side |
| `I2`, `SP` | Device, except cases where the host checks INFO or a response; `both` for end-to-end cases | `wire`, plus `device` or `host` to match the side; `integrated` for applicable bus-operation, configuration, state, counter, timing and failure cases |
| `US`, `RC` | Set for each case | `wire` where a fake peer can exercise the case, plus `host` or `device` to match the side; `integrated` for USB reset, removal and reboot, and for applicable state, counter, timing and failure cases |

**Integrated selection.** Require all applicable I²C/SPI transfer, configuration,
electrical, state, counter, timing and failure variations, including sentinels.
Reset-only or fake-peer runs cannot establish this profile. Observe the actual
combination with USB/bus traces and instrument otherwise unobservable events.

**Wire selection for `US` and `RC`.** A fake peer can exercise a case when
reports, control transfers, simulated session events and virtual time decide the
result, as in RC-014, RC-038 and US-042. Mark `wire` `not_applicable`, with the
reason, only when the case depends on a real USB stack, operating system or
physical detach, as in RC-053.

Assign profiles per variation. Host-only fabricated INFO/response injection
may be `not_applicable` to integrated testing, with a reason; retain applicable
end-to-end variations as required. Fixed characteristics/absent capabilities
follow the applicability rules; missing equipment, fault injection or adequate
observations mean `skip`/`inconclusive`, not exemption. Suite approval reviews
every assignment and reason.

A suite is ready for approval when all case fields are complete, every requirement
is covered or has a reviewed untestability reason, and someone other than the
author checked expected bytes. Report complete-case counts per profile.

## Recording a run

A run record contains:

- the profile, protocol version and suite revision;
- the Git tag or commit of the protocol text tested against;
- the implementation, tool and firmware revisions;
- the environment: operating system, backend, host controller, hubs, board, bus
  controller and test devices, where they apply;
- the start and end times;
- the result of each required case: `pass`, `fail`, `skip` or `inconclusive`,
  with a reason for each skip or inconclusive result and a link to the log or
  trace;
- the number of required cases in each result category, which add up to the
  number of required cases; and
- the cases that did not apply, listed separately with their reasons.

Failed, skipped or inconclusive required cases block the claim. Keep every
attempt; reruns identify the earlier attempt and reason.

## Requirement coverage

This table shows where each part of the protocol is tested. A scenario can
appear in more than one row.

| Protocol section | Scenarios |
| --- | --- |
| [Interface and endpoints](openhidbus-protocol.md#interface-and-endpoints) | TR-012, TR-013, TR-016 to TR-018, TR-038, TR-060 |
| [Report IDs](openhidbus-protocol.md#report-ids), [report descriptor](openhidbus-protocol.md#report-descriptor) and [Feature reports](openhidbus-protocol.md#feature-reports) | TR-007, TR-015, TR-016, TR-018 to TR-020, TR-040, TR-041, TR-045, TR-046, TR-050, TR-060, DI-001, DI-005, DI-014 to DI-017 |
| [Frames](openhidbus-protocol.md#frames) | TR-001 to TR-011, TR-022, TR-023, TR-049, TR-051, TR-053 to TR-059, LC-017 |
| [Messages](openhidbus-protocol.md#messages) | LC-014, LC-015, LC-038, LC-043, LC-045 |
| [Requests and responses](openhidbus-protocol.md#requests-and-responses) | LC-001 to LC-003, LC-016, LC-061, LC-062, LC-087, LC-089 |
| [Checking a request](openhidbus-protocol.md#checking-a-request) | LC-004 to LC-007, LC-025, LC-038, LC-039, LC-091 to LC-094, LC-096, RC-038, RC-044, RC-054, SP-035 to SP-038, SP-049, SP-053, SP-059 |
| [Status values](openhidbus-protocol.md#status-values) and [valid responses](openhidbus-protocol.md#valid-responses) | LC-009, LC-019 to LC-023, LC-055 to LC-058, LC-064, LC-065, LC-090, RC-045, SP-035 to SP-043, SP-049, SP-050 |
| [Sequence numbers](openhidbus-protocol.md#sequence-numbers) | LC-005, LC-007, LC-008, LC-029, LC-048, LC-053, LC-054, LC-076, LC-087, LC-088, US-053 |
| [Time limits](openhidbus-protocol.md#time-limits) | TR-036, LC-011 to LC-013, LC-049, LC-060, LC-063, LC-066, LC-077, SP-051 to SP-054, SP-057 |
| [Transport failures](openhidbus-protocol.md#transport-failures) | TR-006 to TR-011, TR-014, TR-017, TR-024 to TR-026, TR-032, TR-035 to TR-037, TR-043, TR-047, TR-048, TR-052, TR-059, LC-010, LC-067, LC-068, LC-098, RC-006, RC-011, RC-023, SP-042 |
| [USB sessions](openhidbus-protocol.md#usb-sessions) | US-006, US-007, US-009 to US-011, US-026 to US-028, US-034, US-037, US-042 to US-044, US-046 to US-053, US-057, LC-037, RC-002, RC-056 to RC-060, SP-045 |
| [Channel states](openhidbus-protocol.md#channel-states) | LC-024, LC-031, LC-040 to LC-042, LC-050 to LC-052, LC-083 to LC-086, LC-100, LC-101, RC-035, RC-036, RC-038, RC-039, RC-044, SP-040, SP-041, SP-043, SP-044 |
| [Shared hardware](openhidbus-protocol.md#shared-hardware) | LC-018, LC-025, LC-030, LC-032 to LC-035, LC-044, LC-059, LC-083 to LC-086, LC-100, SP-044, SP-055 |
| [Suspend and resume](openhidbus-protocol.md#suspend-and-resume) | US-001 to US-005, US-012 to US-018, US-054 to US-056, US-058, SP-054 |
| [Channel reset](openhidbus-protocol.md#channel-reset) | LC-003, LC-083 to LC-086, LC-100, RC-001, RC-002, RC-004, RC-005, RC-007 to RC-010, RC-024, RC-026, RC-033, RC-034, RC-043, RC-047, RC-055, RC-063, RC-064, SP-044 |
| [Device Identity](openhidbus-protocol.md#device-identity-report-0x01) and [discovery](openhidbus-protocol.md#discovery) | DI-003 to DI-007, DI-009, DI-012, DI-014 to DI-017, US-027, RC-029, RC-052 |
| [System Reset](openhidbus-protocol.md#system-reset-report-0x02) | RC-012 to RC-017, RC-020, RC-026, RC-028, RC-032, RC-049 to RC-053, RC-056 to RC-062 |
| [I²C INFO](openhidbus-protocol.md#i²c-info) and [SPI INFO](openhidbus-protocol.md#spi-info) | DI-002, DI-003, DI-010, DI-016, LC-069, LC-071, LC-073, LC-082, RC-042, SP-001, SP-002, SP-041, SP-045, SP-053, SP-056, SP-060 |
| [Counters](openhidbus-protocol.md#counters), including [I²C](openhidbus-protocol.md#i²c-counter-rules) and [SPI](openhidbus-protocol.md#spi-counter-rules) rules | TR-023, TR-049, TR-054 to TR-058, LC-026, LC-027, LC-033, LC-059, LC-073, LC-080 to LC-082, LC-095, LC-097, LC-098, TR-011, TR-059, TR-053, LC-004, RC-054, US-011, I2-002, I2-030, I2-031, I2-040, SP-032, SP-033, RC-001, RC-005, RC-007, RC-009, RC-065, SP-058 |
| [I²C](openhidbus-protocol.md#i²c) | All `I2` scenarios |
| [I²C transfer forms](openhidbus-protocol.md#i²c-transfer) and [request validation](openhidbus-protocol.md#checking-a-request) | I2-035, I2-043 to I2-049, I2-069 |
| [Count-prefixed read](openhidbus-protocol.md#count-prefixed-read) | I2-042 to I2-044, I2-046, I2-049 to I2-060, I2-064, I2-066 to I2-070 |
| [Read-direction address probe](openhidbus-protocol.md#read-direction-address-probe) | I2-045 to I2-049, I2-058, I2-060 to I2-063, I2-065 to I2-069 |
| [I²C timing](openhidbus-protocol.md#i²c-info) and [time limits](openhidbus-protocol.md#time-limits) | I2-057 to I2-060, I2-062 |
| [I²C counters](openhidbus-protocol.md#i²c-counter-rules) and [channel states](openhidbus-protocol.md#channel-states) | I2-053, I2-064 to I2-066, I2-069 |
| [Transport failures](openhidbus-protocol.md#transport-failures), [USB sessions](openhidbus-protocol.md#usb-sessions) and [channel reset](openhidbus-protocol.md#channel-reset) | I2-056, I2-060, I2-067, I2-068 |
| [SPI](openhidbus-protocol.md#spi) | All `SP` scenarios |
| [SPI configuration](openhidbus-protocol.md#spi-configuration) | SP-035 to SP-047, SP-054, SP-057 to SP-059 |
| [Chip-select polarity and disable](openhidbus-protocol.md#chip-select-polarity-and-disable) | SP-021, SP-046, SP-047, SP-061, SP-062 |
| [Three-wire mode](openhidbus-protocol.md#three-wire-mode) | SP-048 to SP-050, SP-055 |
| [SPI delays](openhidbus-protocol.md#spi-delays) | SP-038, SP-039, SP-051 to SP-054, SP-057, SP-060 |
| [Security](openhidbus-protocol.md#security) | Malformed input: TR-006 to TR-011, TR-016, DI-002, DI-003, DI-014, DI-016; counter privacy: LC-080, LC-081 |

## Report and message examples

These examples illustrate encodings. They are not executable vectors.

### Device Identity

This 64-byte [Device Identity report](openhidbus-protocol.md#device-identity-report-0x01)
advertises two I²C channels and one SPI channel. The example uses signature
`OHB1`, protocol version 1, board name `BOARD`, MCU name `DEMO`, firmware
version 1.2.3 and adapter session 1. Zeros pad both names and fill the reserved
bytes. The session occupies report bytes 6–7 as `01 00`; the board and MCU names
start at offsets 8 and 16.

```text
01 4f 48 42 31 01 01 00 42 4f 41 52 44 00 00 00
44 45 4d 4f 00 00 00 00 01 02 03 02 01 00 00 00
00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
```

### Messages and System Reset

Message bytes below exclude the report ID and frame headers. Each example
assumes a valid, operational channel advertising the required capabilities
and limits.

- **I²C write-read:** request
  `01 00 20 00 01 00 02 00 50 00 10` writes `10` to seven-bit address
  `0x50` and requests two read bytes. An OK response returning `aa bb` is
  `01 00 20 00 01 00 02 00 50 00 aa bb`.
- **Unknown command:** on an I²C channel, with no duplicate sequence, request
  `03 00 7f 00 00 00 00 00 00 00` gets
  `03 00 7f 03 00 00 00 00 00 00`. With a duplicate sequence, its response is
  `03 00 7f 08 00 00 00 00 00 00`. Responses
  `03 00 7f 00 00 00 00 00 00 00` and `03 00 7f 01 00 00 00 00 00 00` are
  invalid. For the assigned I²C write-read above,
  `01 00 20 03 00 00 00 00 50 00` is also invalid.
- **I²C partial read:** request `04 00 20 00 00 00 02 00 50 00` asks for two
  bytes. If the first byte `aa` is ACKed and a timeout then ends the read with
  safe cleanup, the response can be `04 00 20 13 00 00 01 00 50 00 aa`.
- **I²C count-prefixed read:** request
  `01 00 20 00 02 00 ff ff 50 00 10 20` writes two bytes, then reads Count
  and data. An OK response with Count=3 and data `aa bb cc` is
  `01 00 20 00 02 00 04 00 50 00 03 aa bb cc`. The two-byte write shows
  that the protocol is not restricted to a one-byte SMBus command.
- **Standalone count-prefixed read:** request
  `02 00 20 00 00 00 ff ff 50 00` has no write phase. Count=1 and data `aa`
  produce `02 00 20 00 00 00 02 00 50 00 01 aa`.
- **Read-direction probe:** request `03 00 20 00 ff ff 00 00 50 00` has no
  payload. ACK and completed STOP produce
  `03 00 20 00 00 00 00 00 50 00`; address NACK produces
  `03 00 20 10 00 00 00 00 50 00`. Neither response contains data.
- **Invalid Count:** request `05 00 20 00 01 00 ff ff 50 00 10` receives
  Count=0. After NACK of Count and safe cleanup, the response is
  `05 00 20 16 01 00 01 00 50 00 00`. If safe cleanup fails, status is
  `15` instead of `16`.
- **Count-prefixed read framing:** the two-byte-write request above has 12
  message bytes. Its one-frame report is `21 03 00 0c`, followed by those
  bytes and 48 zero padding bytes. Count=255 produces a successful response
  of 266 message bytes, including 256 received bytes. Its five frames carry
  60, 60, 60, 60 and 26 message bytes. This needs `max_read>=256` and
  `max_message_size>=266`.
- **SPI partial read:** for mode 0, active-low select 0 and half duplex,
  request `02 00 40 00 01 00 02 00 00 10 ff 9f` writes `9f` and then
  requests two bytes using `ff` as fill. If safe timeout cleanup follows
  one reliable read byte `aa`, the response is
  `02 00 40 13 01 00 01 00 00 10 aa`. A later byte after an unreliable
  first byte cannot be returned as the prefix.
- **System Reset write:** report `0x02`, action `0x01`, and 62 reserved
  bytes set to zero. The complete 64-byte report has no command envelope.
- **System Reset ready:** report `0x02`, status `0x00`, and 62 reserved
  bytes set to zero.
- **System Reset rebooting:** report `0x02`, status `0x01`, and 62 reserved
  bytes set to zero.

### Clock-first message examples

Each row is an independent case. Bytes exclude HID framing. Assume a safe
channel in state 3, no remembered sequence, and support for the exact rates
shown. For the negative cases inject otherwise valid requests. Only the
successful clock commands move the channel to state 0. Reset restores the
startup clock but leaves state 3; resource contention prevents execution.

| Channel and case | Request | Response |
| --- | --- | --- |
| I²C `0x21`: write before clock | `01 00 20 00 01 00 00 00 50 00 aa` | `01 00 20 0b 00 00 00 00 50 00` |
| I²C `0x21`: 100000 Hz | `02 00 21 00 00 00 00 00 00 00 a0 86 01 00` | `02 00 21 00 00 00 00 00 00 00 a0 86 01 00` |
| I²C `0x21`: reset | `03 00 22 00 00 00 00 00 00 00` | `03 00 22 00 00 00 00 00 00 00` |
| I²C `0x21`: reset, resource busy | `04 00 22 00 00 00 00 00 00 00` | `04 00 22 09 00 00 00 00 00 00` |
| SPI `0x41`: mode 0, active-low select 0, write before clock | `01 00 40 00 01 00 00 00 00 00 ff aa` | `01 00 40 0b 00 00 00 00 00 00` |
| SPI `0x41`: 1000000 Hz ceiling | `02 00 41 00 00 00 00 00 00 00 40 42 0f 00` | `02 00 41 00 00 00 00 00 00 00 40 42 0f 00` |
| SPI `0x41`: reset | `03 00 42 00 00 00 00 00 00 00` | `03 00 42 00 00 00 00 00 00 00` |
| SPI `0x41`: reset, resource busy | `04 00 42 00 00 00 00 00 00 00` | `04 00 42 09 00 00 00 00 00 00` |

Complete INFO examples below contain the report ID, all 63 data bytes and zero
counters/reserved fields. They use the current layouts and are not executable
vectors. Each has `max_message_size = 1022` and `operation_ms = 1000`.
The I²C examples show state 3, features `0x1f`, topology 1, a 100000 Hz clock,
256-byte write/read limits and `stretch_ms = 10`. Their session copies match
the Identity example except for the deliberately mismatched session-2 example.
The SPI example has state 3, features `0xf1`, no configuration capabilities,
1 MHz current/minimum and 20 MHz maximum clocks, 128-byte write/read/exchange
limits, one active-low select, zero settings and post-transfer delay, and
unsupported word delay (`ff` at offset 31):

- I²C 0, `session_id = 1`:
  `20 03 1f 01 01 00 fe 03 a0 86 01 00 00 01 00 01 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- I²C 1, `session_id = 1`:
  `22 03 1f 01 01 00 fe 03 a0 86 01 00 00 01 00 01 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- I²C 0, mismatched `session_id = 2`:
  `20 03 1f 01 02 00 fe 03 a0 86 01 00 00 01 00 01 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- SPI 0, `session_id = 1`:
  `40 03 f1 00 01 00 fe 03 40 42 0f 00 40 42 0f 00 00 2d 31 01 80 00 80 00 80 00 e8 03 01 00 00 ff 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`

### SPI configuration message examples

These are independent cases, not a sequence applied to the SPI INFO example
above. Assume a safe SPI channel advertising all five configuration features,
one select, valid timing limits and no remembered sequence. Counts and targets
are zero; bytes exclude HID framing.

| Case | Request | Response |
| --- | --- | --- |
| Select 0 active-high; settings and delays zero | `01 00 43 00 00 00 00 00 00 00 01 00 00 00 00` | `01 00 43 00 00 00 00 00 00 00 01 00 00 00 00` |
| Disable automatic select; polarity and delays zero | `02 00 43 00 00 00 00 00 00 00 00 01 00 00 00` | `02 00 43 00 00 00 00 00 00 00 00 01 00 00 00` |
| Enable three-wire; polarity and delays zero, automatic select enabled | `03 00 43 00 00 00 00 00 00 00 00 02 00 00 00` | `03 00 43 00 00 00 00 00 00 00 00 02 00 00 00` |
| Active-high, automatic select disabled, three-wire enabled, post-transfer 1000 microseconds and word 10 microseconds; budget permits | `04 00 43 00 00 00 00 00 00 00 01 03 e8 03 0a` | `04 00 43 00 00 00 00 00 00 00 01 03 e8 03 0a` |
| Invalid word-delay sentinel | `05 00 43 00 00 00 00 00 00 00 00 00 00 00 ff` | `05 00 43 05 00 00 00 00 00 00` |
| Reserved settings bit | `06 00 43 00 00 00 00 00 00 00 00 04 00 00 00` | `06 00 43 01 00 00 00 00 00 00` |
| Earlier draft's 11-byte polarity request | `07 00 43 00 00 00 00 00 00 00 01` | `07 00 43 01 00 00 00 00 00 00` |
| Earlier draft's individual select-disable command | `08 00 44 00 00 00 00 00 00 00 01` | `08 00 44 03 00 00 00 00 00 00` |

The first four responses are `OK` and require subsequent INFO verification.
The first six requests use `SET_CONFIG`, including every configuration field.
The remaining responses are errors and change no setting. In separate cases,
unsupported fields accept only their fixed values: the INFO polarity mask,
clear unsupported settings bits and zero unsupported delays. Word delay is
zero in a successful response when unsupported; INFO still contains `ff`.

## Scenarios

IDs are stable, so the numbering can have gaps.

### Transport

Test [eventual delivery](openhidbus-protocol.md#interface-and-endpoints)
separately from the [host's deadline](openhidbus-protocol.md#time-limits).
A backend timeout alone cannot establish that the adapter missed its
preparation deadline or failed to deliver a ready frame. Apply the finite-window
limitations described under [Writing a test case](#writing-a-test-case).

| ID | Case | Expected behavior |
| --- | --- | --- |
| TR-001 | A 60-byte message, or a 61-byte message | The 60-byte case uses one frame with START and END, index 0 and length 60. The 61-byte case uses two frames: START, index 0, length 60; then END, index 1, length 1 |
| TR-002 | A receiver gets a valid frame whose unused fragment bytes are nonzero | The receiver ignores the unused bytes when reassembling. Senders must not leave old data in those bytes, but zero padding is not required |
| TR-003 | Output continuation skips, repeats or reverses a frame index | Discard the partial message and offending frame; wait for START |
| TR-004 | An incomplete Output message waits without another frame or session end | Retain it without an assembly timer; accept a valid next continuation |
| TR-005 | Valid Output START arrives during a partial request | Drop the partial request and begin the new one |
| TR-006 | Wrong-length Input report identifying an advertised channel during a partial response | Discard the report and partial response, stop Output on that channel, and report the failure and any unknown completion |
| TR-007 | Input report with an unadvertised ID while requests are outstanding | Stop Output on the interface, discard all partial Input messages, and report every unresolved request as completion unknown; later Input does not resolve them |
| TR-008 | Invalid or out-of-order Input frame on an advertised channel | Discard the frame and any partial response, stop Output on that channel, and report the failure and any unknown completion |
| TR-009 | Input START arrives while a partial Input response exists | Discard both messages, stop Output on that channel, and report the outstanding request as completion unknown |
| TR-010 | Complete Input message is shorter than the 10-byte common header | Do not correlate partial fields; stop Output on that channel and report the outstanding outcome as unknown |
| TR-011 | Output ordering fails on a channel | Publish state 1 and discard its Output until a new USB session; send no response, not even `CONTROLLER_INHIBITED`. Each Output report that arrives after the failure adds one to `counter_discards` |
| TR-012 | A response frame remains ready while other channels send, under the active-session and transport conditions for Input fairness | Send no more than one frame from each other channel before serving the waiting frame |
| TR-013 | A response remains ready in an active session, the adapter is not rebooting, the channel has no adapter-side transport failure, USB is working and unsuspended, and the host reads | Pass and record the observed delivery time if the frame arrives within the window. Otherwise the result is inconclusive; the protocol does not set an upper delivery bound |
| TR-014 | Input START or continuation arrives on an active channel with no outstanding request | Stop Output on that channel immediately; do not retain the unsolicited partial response |
| TR-015 | `GET_REPORT(Feature)` requests fewer than 64 data bytes | Stall the request |
| TR-016 | Inject a malformed report ID, length or payload in separate Input and Output cases | Neither interrupt endpoint halts. Check host and adapter behavior separately as described below |
| TR-017 | USB endpoint halt occurs | Stop Output on every channel, discard partial Input, treat unresolved requests as completion unknown and begin a new USB session before further use |
| TR-018 | Control request reads or writes stream data reports | Stall `GET_REPORT(Input)` and `SET_REPORT(Output)` |
| TR-019 | Feature read, a write to Identity or INFO, or an idle or protocol class request | Feature reads return a snapshot; writes to Identity or INFO stall; none of these requests change OHBP state |
| TR-020 | Feature `GET_REPORT` or `SET_REPORT(0x02)` arrives during a multi-second transfer or wedged bus | Answer or complete the status stage promptly on the control endpoint without waiting for active bus work, another channel command or Input delivery |
| TR-022 | Channel has `max_message_size = 60` and receives a 60-byte START without END | Invalid: the message reaches the limit without END. Drop the frame and any partial message |
| TR-023 | Read `counter_discards` before and after the replacement in TR-005, with no other discards | The counter stays unchanged |
| TR-024 | Late Input arrives on a channel after its transport failure | Ignore it; healthy channels are not affected |
| TR-025 | END delivery uncertain, validated response arrives before timeout | Use the reported outcome; do not replay |
| TR-026 | END delivery uncertain, no valid response by timeout | Treat as transport failure; discard partial Input and do not replay |
| TR-032 | Failed Output submitted some frames, but provably not the END frame, and nothing remains queued | The request did not start; send a new request whose START replaces the partial message |
| TR-035 | A send reports failure while its END may still be queued | Do not send a replacement START. Use a valid response if it arrives; otherwise treat it as a transport failure |
| TR-036 | No valid response arrives by the host's finite, backend-specific deadline, which allows at least `operation_ms` plus its expected USB delivery time | Treat it as a transport failure; do not replay |
| TR-037 | A channel has stopped Input and Output after an adapter-side transport failure; the session remains active and the adapter is not rebooting | Valid INFO and other advertised Feature reads remain available |
| TR-038 | A response is ready when System Reset is accepted or the session ends | Stop sending the old response; eventual delivery is not required |
| TR-040 | A selected HID backend supplies an Input report ID separately from a 63-byte payload | Reconstruct a 64-byte canonical data report once, then validate byte 0 as the channel report ID |
| TR-041 | A selected HID backend already includes the report ID in its 64-byte buffer | Validate the existing byte 0; do not prepend or remove another byte |
| TR-043 | Some response frames are committed to the IN endpoint, then endpoint queueing fails | Publish the adapter-side transport failure for that channel, stop further Input and Output there, and preserve the per-channel boundary |
| TR-045 | A selected HID backend supplies a Feature report ID separately from a 63-byte payload | Reconstruct a 64-byte canonical Feature report and validate its expected report ID |
| TR-046 | A backend returns neither a canonical 64-byte buffer nor 63 bytes plus a separate ID | Reject the report before framing or correlation |
| TR-047 | A host backend closes the handle or reports confirmed disconnect while requests are outstanding | Treat every dependent request as completion unknown, stop use of the old handle and recover through a new session |
| TR-048 | The backend reports an Input queue overflow while responses on channels A and B may be outstanding | Treat both channels as transport failures and require a new session before reuse |
| TR-049 | A valid START creates a partial message, then a continuation with an invalid fragment index arrives | Discard the offending frame and partial message; increment `counter_discards` by two, once for the frame and once for the partial message |
| TR-050 | `GET_REPORT(Feature)` requests more than 64 bytes | Return exactly 64 bytes without treating the extra requested length as part of the Feature report |
| TR-051 | A sender sends a short fragment after a controlled prior message contained a distinctive pattern; use instrumentation or another controlled method to track whether old data reaches unused bytes | No old data is left in the unused bytes. Nonzero freshly generated padding is allowed; matching byte values alone do not prove old data was retained |
| TR-052 | The host's deadline expires while a response is ready but delayed, with no adapter-side transport failure or session change | The host treats the outcome as unknown, sends no channel reset and waits for a new session before reuse. A host timeout alone does not require the adapter to publish state 1; ignore a late response |
| TR-053 | On a ready channel, send START for a valid two-frame request. In separate runs, inject a short Output report with that channel's ID or a 64-byte Output report with an unknown ID. Then send the original END continuation | The adapter drops the injected report without responding and preserves the partial request. With no contention or faults, it executes the original request exactly once and returns one `OK` response. The short report adds one to `counter_discards`; the unknown ID changes no counter |
| TR-054 | An Output frame sets any reserved bit in `frame_flags` | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-055 | An Output frame has `fragment_length` 0, or 61 or greater | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-056 | An Output frame without END has `fragment_length` 1 to 59. Test it as a START and as a continuation | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-057 | An Output START frame has a nonzero `fragment_index` | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-058 | An Output continuation has no previously started message | Drop the frame without a response; increment `counter_discards` once; wait for START |
| TR-059 | Output ordering fails while the adapter holds a partial Output message on a channel. One more Output report then arrives, with no other discards | `counter_discards` increases by one, for the later report only. The cleared partial message is not counted |
| TR-060 | Read the adapter's device, configuration, interface, endpoint and report descriptors at each supported speed | One HID interface with class, subclass and protocol `0x03`, `0x00`, `0x00`; one interrupt OUT and one interrupt IN endpoint with `wMaxPacketSize` 64; `bInterval` 1 at full speed or 1 to 4 at high speed; exactly one application collection with Usage Page `0xFF4F` and Usage `0x4842`; every report is 64 bytes including its ID, and no reserved report ID is declared |

**TR-016 test method.**

- **Input:** The host treats invalid Input as a transport failure (TR-006 to TR-010).
- **Output:** The adapter drops invalid frames without a response (TR-003,
  TR-053 to TR-058) and applies request validation to complete messages
  (LC-004 to LC-006).

**TR-054 to TR-057 test method.** Make each injected frame valid apart from the
fault under test. Run each case twice, with and without a partial message, and
read `counter_discards` before and after. The run with a partial message needs
`max_message_size >= 61`, so that a 60-byte START without END can be held. If no
channel allows that, only that run is not applicable.

**TR-053 applicability.** Choose a channel that accepts a 61-byte request:
`max_message_size >= 61` and either an I²C write of 51 bytes (`max_write >= 51`)
or an SPI write of 50 bytes (`max_write >= 50` and `max_exchange >= 50`).
The SPI request includes the mandatory `fill` byte. A channel limited to
60 message bytes discards the initial START instead (TR-022).

**TR-053 preconditions.** Before each run, the channel is ready with a
committed clock, no outstanding request and no partial message. The request
uses a nonzero `seq` different from the last answered sequence. The injected
report is the only malformed traffic in the run.

**TR-059 test method.** Use instrumentation or a controlled fake to cause the
ordering failure without dropping a report to do it. The channel needs
`max_message_size >= 61` to hold a partial message.

**TR-002 and TR-051 test method.** For TR-002, inject nonzero unused bytes and
check that the receiver ignores them. For TR-051, control or observe buffer
reuse and use instrumentation or an equivalent controlled method to track the
origin of unused bytes. Record the method and evidence. Nonzero padding or a
match with earlier byte values alone is not a sender failure. If the origin
cannot be established, record a skip or inconclusive result rather than
assuming the bytes are retained data.

### Request lifecycle

| ID | Case | Expected behavior |
| --- | --- | --- |
| LC-001 | Output arrives while the request is executing or before its final response frame is committed to the IN endpoint | Discard it without response or later execution |
| LC-002 | Output arrives after the host validated the complete response, before firmware handles the IN-complete event | Accept it as the next request |
| LC-003 | Complete channel-reset request arrives during an active bus transaction | Discard it without aborting the transaction or executing the reset later |
| LC-004 | Complete request with a short header or zero `seq`, then a valid request after `operation_ms` in an adapter-side test | Discard the first request without execution or a response, and add one to `counter_discards`; process the second normally |
| LC-005 | Remembered `seq` and malformed command data | Return `DUPLICATE` before command-specific validation |
| LC-006 | Unknown command and otherwise malformed command data | Return `UNKNOWN_COMMAND` before command-specific validation |
| LC-007 | A non-duplicate request receives a pre-execution rejection, then its `seq` is reused | Remember the rejected request's `seq`; return `DUPLICATE` for the reuse |
| LC-008 | Host receives `DUPLICATE` for a request sequence used earlier | This copy did not execute; the earlier request may have |
| LC-009 | Complete response has the wrong `seq` or `cmd` | Stop Output on that channel and report any outstanding completion as unknown |
| LC-010 | Response arrives when the host has no outstanding request on an active channel | Treat it as a transport failure and stop Output on that channel |
| LC-011 | Request waits for a shared resource until the adapter's cutoff | Return `RESOURCE_BUSY` with zero counts; do not start the command; leave INFO state unchanged and prepare the response within `operation_ms` |
| LC-012 | I²C request is executing and waits for a free bus until the cutoff, before START | Return `BUS_BUSY` with zero progress if safe cleanup is established |
| LC-013 | SPI request has entered execution but times out before attempting select assertion | Return `BUS_TIMEOUT` with zero progress if safe cleanup is established |
| LC-014 | Clock or reset response uses a nonzero request `target` | Echo `target` unchanged in the response |
| LC-015 | Request status field is nonzero | Ignore it for execution; a valid request executes normally |
| LC-016 | A response is ready while its channel is inhibited | Do not delay it solely because the channel is inhibited |
| LC-017 | Interleave frames of two multi-frame requests on independent channels using the same `seq` | Reassemble each request separately and match each response to its channel |
| LC-018 | Shared hardware becomes unsafe, including when a dependent channel has a prepared response that would normally leave it operational | Publish state 1 for every dependent channel; the prepared response does not restore state 0. Unrelated channels continue. For the reset-response first-frame overlap, see LC-083 |
| LC-019 | Response differs from its request in channel, `seq`, `cmd` or `target`, or breaks a status, length, count or data rule | Treat it as a transport failure |
| LC-020 | Clock or reset target does not match the request echo | Treat an echoed target mismatch as a transport failure |
| LC-021 | Host detects an invalid status for a clock or reset command | Treat it as a transport failure; do not treat the invalid family status as a bus result |
| LC-022 | I²C clock response contains `ADDRESS_NACK` or `DATA_NACK` | Reject as invalid status applicability |
| LC-023 | SPI clock or reset response contains a bus-specific I²C status | Reject as invalid status applicability |
| LC-024 | A transfer or clock request returns `INTERNAL` on a synchronized stream. Attempt a channel reset with no independent unsafe event or transport failure | Do not replay the original operation. Inhibit bus work throughout recovery. Check `1 → 2 → 0` on success with a clock set, `1 → 2 → 3` on success without one, and `1 → 2 → 1` on execution failure. A pre-execution rejection leaves state 1 without publishing state 2. For a new shared fault see LC-085, LC-086 and LC-100 |
| LC-025 | Shared resource becomes unsafe while a request waits for it | Return `CONTROLLER_INHIBITED` with zero counts before bus setup |
| LC-026 | Channel reset and existing counters | Keep every counter value; increment only for confirmed events |
| LC-027 | An execution fault response is prepared but lost in transport, or transport fails without a fault response | Increment `counter_faults` once in the first case and not at all in the second; pre-execution rejections and `BUS_BUSY` also do not count |
| LC-029 | `seq` 1 follows `seq` `0xffff` | Accept the request normally |
| LC-030 | Channel shares an unsafe resource and is reset while another dependent channel is still unsafe | The reset does not succeed; every dependent channel remains inhibited |
| LC-031 | Inhibited channel with intact stream receives a valid transfer or clock command | Return `CONTROLLER_INHIBITED` without execution |
| LC-032 | Shared controller switches from channel A at 100 kHz to B at 400 kHz and back | A's next transfer uses its routing and 100 kHz; B's committed clock stays at 400 kHz |
| LC-033 | Ready channel A's shared-controller setup fails because its committed clock or routing cannot be confirmed; cleanup is safe and shared hardware remains safe | No bus activity; return `BUS_ERROR` with zero progress. Publish state 0 or 1. If state 0, later bus work still uses the committed clock and correct routing. `counter_faults` increments; I²C `counter_transactions` does not |
| LC-034 | Shared SPI controller cannot verify selected mode while committed clock and routing remain verified | No select assertion; zero progress, state 0 and `BUS_ERROR` after safe cleanup, otherwise `INTERNAL` |
| LC-035 | Shared controller setup is stopped at the adapter's cutoff or by suspend; safe state reached, committed clock and routing confirmed | Return `BUS_TIMEOUT` with zero counts and state 0; prepare the response within `operation_ms` |
| LC-037 | Routine clock command succeeds but its next INFO read shows a different `session_id` | Do not rely on the clock result for the new session; stop all channels, mark unresolved work unknown and restart discovery |
| LC-038 | Request payload exceeds `max_write` and also pushes message length above `max_message_size` | Discard during reassembly without a response; `LIMIT` applies only when the message fits `max_message_size` |
| LC-039 | Clock request has nonzero `write_count` and `0 Hz` parameter | Return `MALFORMED` before parameter validation |
| LC-040 | Clock command fails and the previous rate is restored and verified | Return `BUS_TIMEOUT` or `BUS_ERROR`; leave INFO state (0 or 3) and the committed clock unchanged |
| LC-041 | Clock command fails and the previous rate cannot be verified; no shared hardware has become unsafe | Return `BUS_TIMEOUT` or `BUS_ERROR` with state unchanged or 1; use `INTERNAL` and state 1 if safety cannot be established |
| LC-042 | Transfer returns `BUS_TIMEOUT`, `BUS_ERROR` or an I²C bus status after safe cleanup with clock and routing verified | INFO state is 0; the channel accepts the next request |
| LC-043 | Ordinary numeric-count I²C transfer or SPI exchange returns `OK` with a short count, even though the message length matches its returned `read_count` | Reject the response as a transport failure, not a successful partial operation. Count-prefixed reads and read-direction probes use their own response-count rules |
| LC-044 | Ready channel's shared-controller setup times out; cleanup is safe and shared hardware remains safe, but the committed clock or routing cannot be verified | Return `BUS_TIMEOUT` with zero counts and state 0 or 1. If state 1, the next otherwise valid transfer gets `CONTROLLER_INHIBITED`; if state 0, later bus work still uses the committed clock and correct routing |
| LC-045 | A clock response has the correct length for `OK`, `BUS_TIMEOUT`, or `BUS_ERROR`, but one count is nonzero | Reject it as a transport failure |
| LC-048 | An adapter answers three otherwise valid requests with sequences 10, 11, 10 in one session | The third request is not a duplicate of the first: only 11 is remembered |
| LC-049 | A response-bearing request is interrupted by session end, accepted System Reset or an adapter-side transport failure that prevents its response before `operation_ms` | The old response need not be prepared or delivered |
| LC-050 | A clock or reset returns `OK`, but INFO cannot confirm the expected session, ready state and committed clock, or the retained settings after an SPI reset | Do not start a transfer or exchange on that channel until it is recovered and confirmed. For example, `OK` for a reset does not override a following INFO read that reports state 1 |
| LC-051 | A clock or reset returns `OK`, and INFO confirms the expected session, ready state and committed clock, plus the retained settings after an SPI reset | A transfer or exchange may proceed on that channel |
| LC-052 | A clock or reset returns `OK` and the host wants to send another request on that channel | Read INFO and check the expected session, state and clock first, plus the retained settings after an SPI reset |
| LC-053 | A `DUPLICATE` response follows an earlier possible copy of the same operation whose outcome is unknown | The present copy did not execute; the operation remains completion unknown and is not replayed automatically |
| LC-054 | A fake adapter injects a valid `DUPLICATE` response for a new owner's request after clean handover. The earlier operation is known to be unrelated | The new request did not execute; its outcome is not made unknown by the earlier request |
| LC-055 | A response to an assigned command has status `UNKNOWN_COMMAND` | Reject it as an invalid response and treat it as a transport failure |
| LC-056 | An unassigned command with a nonzero, non-duplicate `seq` receives `UNKNOWN_COMMAND` with matching `seq`, `cmd` and `target`, zero counts and no data | Accept the rejection as a valid response |
| LC-057 | An unassigned command repeats the last answered `seq` and receives `DUPLICATE` with matching `seq`, `cmd` and `target`, zero counts and no data | Accept the rejection as a valid response; duplicate checking precedes command checking |
| LC-058 | An unassigned command receives `OK`, `MALFORMED` or any status other than `DUPLICATE` or `UNKNOWN_COMMAND` | Reject it as an invalid response and treat it as a transport failure |
| LC-059 | Independent controllers execute concurrently where supported. A returns `INTERNAL` while B completes a transfer successfully | A enters state 1 and increments its fault counter. B stays ready and its fault counter is unchanged |
| LC-060 | Validation or preparation of a rejection exceeds `operation_ms` without execution starting | The adapter has violated the deadline; it cannot report `BUS_TIMEOUT` on the basis that execution started |
| LC-061 | The final response frame is committed to the IN endpoint, then Output arrives on the same channel | Do not discard it as busy; preserve response frame order |
| LC-062 | A tracked request is executing on channel A and channel B's stream is admitted | The host may send a request on B without waiting for A; each request remains independently tracked |
| LC-063 | An executing request reaches the adapter's cutoff before `operation_ms` | Stop it, perform cleanup and prepare the applicable response within `operation_ms` |
| LC-064 | Either channel reset returns `INVALID`, `UNSUPPORTED` or `LIMIT` with zero counts and no data | Treat the response as a transport failure |
| LC-065 | Either clock command returns `LIMIT`, or SPI clock returns `UNSUPPORTED` | Treat the response as a transport failure |
| LC-066 | A backend read call times out before the host's full `operation_ms` plus expected USB delivery deadline | Continue bounded waiting; do not declare a transport failure solely from that one backend call |
| LC-067 | A backend write call times out, but END remains queued or its delivery is uncertain | Continue waiting for a valid response; do not send a replacement request |
| LC-068 | A backend write call proves that END was not submitted and no frame remains queued | The request did not execute; a fresh request may replace the partial message |
| LC-069 | INFO read overlaps a state and counter commit for a completed command | Return either complete before-snapshot or complete after-snapshot; never mix state, clock and counters |
| LC-071 | A counter update and a state transition occur while an INFO read is copying counters | The reader receives a consistent snapshot from some point during the read, including any valid intermediate snapshot if the events were published separately |
| LC-073 | INFO read overlaps a wrapping counter commit. Test controls/faults/discards from `0xffff` to zero and transactions/TX/RX bytes from `0xffffffff` to zero | Return either the complete pre-wrap or complete post-wrap snapshot; never a mixed generation. No counter saturates |
| LC-076 | In a defensive host test, inject a matching `DUPLICATE` response for the first outstanding request after handover | This request did not run. Preserve any earlier unknown outcome; do not replay it automatically. Use a different nonzero `seq` for the next request. This test does not authorize guessing the previous sequence |
| LC-077 | A backend read call times out while the reader still has outstanding requests and Input could arrive later | Keep the requests outstanding and continue bounded reads; the call timeout alone does not release channel state |
| LC-080 | Compare controlled I²C transfers with the same defined counter events but different payloads or supported device addresses, with no unrelated events | Counter deltas match the defined events and are the same across the pair. A counter coincidentally equal to a payload or address is not a failure; these cases alone do not prove privacy for all inputs |
| LC-081 | Compare controlled SPI exchanges with the same defined counter events but different payloads or supported target settings, with no unrelated events | Counter deltas match the defined events and are the same across the pair. A counter coincidentally equal to a payload or target setting is not a failure; these cases alone do not prove privacy for all inputs |
| LC-082 | A channel has a prepared response whose final frame has not been committed; one new Output report arrives on it, with no other discards | Drop the Output without a response, increment `counter_discards` once and preserve the prepared response. INFO reads remain consistent and can reflect the new counter value while the response is pending |
| LC-083 | Shared hardware becomes unsafe after a reset prepares its `OK` response, before the first frame is sent | Channels go to state 1; the prepared `OK` is still sent. See the steps below |
| LC-084 | Shared hardware becomes unsafe after a reset completes, before its response is prepared | Channels stay in state 1; `OK` is still prepared and sent. See the steps below |
| LC-085 | Shared hardware becomes unsafe during a reset, and the reset then recovers it | The reset returns `OK`; other dependent channels stay inhibited. See the steps below |
| LC-086 | Shared hardware becomes unsafe during a reset, and the reset does not recover it before the cutoff | The reset fails; dependent channels stay inhibited. See the steps below |
| LC-087 | On one ready, clocked channel, send three valid bus writes with `seq` 11, 10, 11 without contention, faults or unrelated traffic. Initially no request is outstanding and 11 differs from the last answered sequence. Validate each response before sending the next request. Deliver the final request before firmware handles the IN-complete callback for 10 | Each write executes exactly once and gets one `OK` response. The final 11 is checked against 10, is not discarded as busy and does not receive `DUPLICATE`. Exactly three bus transactions occur, with no extras |
| LC-088 | A new owner can exclude all stale traffic but cannot determine the preceding `seq` on a previously used channel | Send no trial request. Establish a new session and exclude old traffic before use, or leave the channel unused |
| LC-089 | INFO reports state 0 or 3 while the host still awaits a reset response on that channel | Send no next request based on INFO alone. Follow the normal response deadline and check INFO again after `OK` |
| LC-090 | Shared-controller routing verification fails before the cutoff. Cleanup reaches the cutoff but finishes within `operation_ms`; routing remains unconfirmed | With safe cleanup, return `BUS_ERROR` and zero counts, not `BUS_TIMEOUT`, with state 0 or 1 as in LC-044. If the safe state cannot be established, return `INTERNAL` and inhibit the channel. Compare LC-044 where the timeout occurs first |
| LC-091 | An ordinary or count-prefixed I²C transfer is not `10 + numeric_write_count` bytes long, a read-direction probe is not 10 bytes, or an SPI exchange is not `11 + write_count` bytes. Test shorter and longer messages within the common preconditions | Return `MALFORMED` with zero counts and no bus activity; decode I²C sentinels before calculating lengths |
| LC-092 | A clock request is not 14 bytes long, or a reset request is longer than 10 bytes | Return `MALFORMED` with zero counts and no bus activity |
| LC-093 | An I²C transfer has any of target bits 10 to 14 set, or an SPI exchange has any of bits 13 to 15 set | Return `MALFORMED` with zero counts and no bus activity |
| LC-094 | A 10-byte reset request has a nonzero `write_count` or `read_count` | Return `MALFORMED` with zero counts and no bus activity |
| LC-095 | An I²C or SPI fault response reports `write_count = 0xffff`, including when some earlier bytes are known to have been written | `counter_tx_bytes` is the same as before the request |
| LC-096 | A valid read-only request with a nonzero `read_count`: 10 bytes for I²C, or 11 bytes for SPI including `fill`. No contention or faults | Accept it and return `OK` with the requested data; a `read_count` larger than the request data is not a length error |
| LC-097 | A transfer or exchange fails after receiving some bytes reliably, and a later byte is clocked but not reliably received. Safe cleanup succeeds | `counter_rx_bytes` increases by exactly the returned `read_count` |
| LC-098 | An adapter-side transport failure occurs after a transfer or exchange has moved some data bytes. The session continues and the adapter prepares no response | INFO reports state 1. `counter_tx_bytes`, `counter_rx_bytes` and `counter_faults` do not change |
| LC-100 | Shared hardware becomes unsafe during a reset, and the reset gives up before the cutoff | The reset fails with `BUS_ERROR` or `INTERNAL`; dependent channels stay inhibited. See the steps below |
| LC-101 | A clock, reset or `SET_CONFIG` command returns `OK`, then the following INFO read stalls or times out. Separately let a repeated read succeed, and let every read fail until the host's limit | Keep the `OK` result; do not resend the command or treat the failed read alone as a transport failure. Send no further request on the channel until a read succeeds and the checks pass. At the limit, stop reading and leave the channel unused; other channels continue |

**LC-087 test method.** Use bus observation or a controlled fake to count
transactions, and confirm that `counter_discards` does not increase. Observe
that the final request arrives after the response for 10 is committed and
received, but before its IN-complete callback is handled. If that ordering
cannot be established, record the race check as inconclusive; an implementation
without such a callback can still be checked for sequence history and execution.

**LC-098 test method.** Use device-side instrumentation or a controlled fake to
inject the failure and to confirm that no response was prepared. Firmware that
always prepares a response despite such a failure makes this case not
applicable; record the evidence.

**LC-095 and LC-097 test method.** Use controller instrumentation or a
controlled fake, as for I2-013 and I2-040, to establish what progress and which
received bytes the adapter can determine. A bus trace alone cannot show this.

**LC-091 to LC-094 preconditions.** Each request is at least 10 bytes, fits
`max_message_size`, uses a known command and has a nonzero `seq` that differs
from the last answered one. It is otherwise valid. A shorter message is dropped
without a response (LC-004), and an oversized one is discarded during reassembly
(LC-038).

**LC-083 to LC-086 and LC-100 common conditions.** Channel A shares hardware with at least
one other channel and runs a channel reset. The session stays active, no System
Reset is accepted, USB is operational and unsuspended, A has no adapter-side
transport failure, the host keeps reading, and A gets no later reset.

**LC-083 to LC-086 and LC-100 test method.** Use device instrumentation or a
controlled fake to inject the unsafe condition at the point each case names. Record the
event ordering and how each event is observed: reset completion, response
preparation, the unsafe event, INFO publication, first-frame sending and full
response delivery. A fake shows model behavior only, not device conformance. If
the necessary ordering cannot be observed, record a skip or inconclusive result
rather than a failure based only on missing instrumentation.

For LC-083 and LC-084, exercise both successful reset states, 0 and 3. In the
[device guide's strategy](openhidbus-device.md#running-a-request), preparation
is the atomic commit that marks the response prepared and publishes its state
and counter changes, not private response assembly or frame delivery. Other
implementations identify their own preparation event; the protocol does not
require that strategy. LC-084 is not applicable if completion and response
preparation are indivisible in the implementation; record the evidence for
that conclusion.

**LC-083 steps.**

1. Let the reset succeed, publish state 0 or 3 and prepare its `OK` response.
2. Before the first response frame is sent, make the shared hardware unsafe.
3. Check that every dependent channel publishes state 1.
4. Read INFO, starting after inhibition; it reports state 1.
5. Check that the prepared `OK` is sent unchanged, and is not delayed solely
   because of the unsafe condition.

The host side of this situation is LC-050.

**LC-084 steps.**

1. Let the reset complete successfully.
2. Before its result is published or its response is prepared, make the shared
   hardware unsafe.
3. Check that every dependent channel publishes state 1, and that the reset's
   state 0 or 3 does not later replace it.
4. Check that the `OK` response is prepared within `operation_ms` and sent under
   the normal delivery rules.

**LC-085 steps.**

1. While A's reset is executing, make the shared hardware unsafe.
2. Check that every dependent channel, including A, publishes state 1 while the
   reset continues.
3. Before the reset finishes, send a single-frame transfer request on A. It is
   dropped without a response and never executed.
4. Before the cutoff, with no other failure, let recovery continue safely:
   establish the safe state, restore A's committed clock and leave the shared
   hardware safe for every dependent channel.
5. Check that the reset returns `OK` and A publishes state 0 or 3.
6. Check that the other affected channels stay in state 1 until their own resets
   succeed.

**LC-086 steps.**

1. While A's reset is executing, make the shared hardware unsafe.
2. Keep the reset executing until the cutoff, without re-establishing safety and
   restoring the committed clock.
3. Check that every dependent channel publishes state 1.
4. Check that the response is not `OK`: it is `BUS_TIMEOUT` if the reset can be
   stopped in the required safe state, otherwise `INTERNAL`.
5. Check one `counter_controls` increment at execution entry and one
   `counter_faults` increment at response preparation, with no extra control
   increment at completion.

**LC-100 steps.**

1. While A's reset is executing, make the shared hardware unsafe.
2. Before the cutoff, with no suspend, make recovery impossible so that the reset
   gives up.
3. Check that every dependent channel publishes state 1.
4. Check that the response is `BUS_ERROR`, not `BUS_TIMEOUT`, if the adapter
   establishes the required safe state, otherwise `INTERNAL`.
5. Check one `counter_controls` increment at execution entry and one
   `counter_faults` increment at response preparation, with no extra control
   increment at completion.

This case is not applicable to firmware that always keeps trying until the
cutoff; record the evidence.

### Discovery and INFO

| ID | Case | Expected behavior |
| --- | --- | --- |
| DI-001 | `SET_REPORT` to channel INFO | Stall the write without changing the channel or starting bus work |
| DI-002 | I²C and SPI INFO `max_message_size` of 13, 14, 15, 1022 or 1023; test each family separately | Both reject 13 and 1023. I²C accepts 14, 15 and 1022 only if other limits are valid. SPI rejects 14; it accepts 15 and 1022 only if other limits are valid, so `SET_CONFIG` always fits |
| DI-003 | INFO fails any check in its bus's validation list | Exclude that channel; other channels remain usable |
| DI-004 | Device Identity signature or version is unsupported | Reject discovery and do not read or use channel INFO |
| DI-005 | Descriptor channel count differs from Identity channel count | Reject the candidate interface before bus access |
| DI-006 | `mcu_name`, `board_name`, firmware version or USB serial differs across candidates | Do not infer protocol compatibility; use signature, version and capabilities |
| DI-007 | Adapter reports `OHB1` version `0x02` with an otherwise valid descriptor | Reject the unsupported protocol version |
| DI-009 | Device Identity has a malformed `mcu_name` or `board_name` | Treat that name as unavailable without exposing raw bytes; do not reject an otherwise valid Identity report |
| DI-010 | First INFO read of a channel in a new session, before any command | State is 3, or 1 if the channel is not safe to use; counters are zero |
| DI-012 | Descriptor, signature, version or Identity validation fails | Reject the interface; write nothing to it |
| DI-014 | An Identity, INFO, or System Reset read returns the wrong length or report ID but otherwise plausible fields | Reject the report before interpreting its payload; a bad Identity rejects discovery, bad INFO excludes the channel, and bad reset status does not confirm recovery |
| DI-015 | Adapter reports `OHB1` version `0x01`, but its descriptor omits report `0x02` or gives it another usage | Reject before any Output write |
| DI-016 | A Feature report has the right length and ID but a malformed reserved field, range or arithmetic relation | Reject it before using any dependent field: reject Identity, exclude the affected INFO channel, or treat reset status as unconfirmed |
| DI-017 | An otherwise valid descriptor declares a reserved report ID, skips a channel number, or gives a channel report the wrong type, usage or size. Test each separately | Reject the interface before any Output or Feature write |

### I²C

| ID | Case | Expected behavior |
| --- | --- | --- |
| I2-001 | I²C bus unavailable until cutoff, before START | Return `BUS_BUSY` with zero counts if cleanup is safe; otherwise return `INTERNAL` |
| I2-002 | I²C `BUS_BUSY` before START followed by counter read | `counter_transactions` does not increment for the unsuccessful transfer |
| I2-003 | An I²C clock request is within 1 to 1,000,000 Hz but the adapter cannot produce it, a supported transfer fails the timing inequality at that rate, or the rate cannot meet the cutoff requirement. Test each condition separately | Return `UNSUPPORTED`; preserve the previous `clock_hz` |
| I2-004 | I²C receives command `0x21` with a valid clock payload | Process it as the clock command |
| I2-005 | I²C receives command `0x22` with an empty command payload | Process it as the reset command |
| I2-006 | Successful I²C read of one or more bytes | ACK all preceding data bytes, then NACK the last byte before STOP |
| I2-007 | Seven-bit write address is NACKed | Return `ADDRESS_NACK` with zero response write and read counts, whatever `write_count` was requested |
| I2-008 | Ten-bit initial address is NACKed on its second byte | Return `ADDRESS_NACK` with zero write and read counts |
| I2-009 | Standalone ten-bit read header is NACKed after repeated START | Return `ADDRESS_NACK` with zero write and read counts |
| I2-010 | I²C probe address is NACKed | Return `ADDRESS_NACK` with zero write and read counts |
| I2-011 | I²C probe address is ACKed and STOP succeeds | Return `OK` with zero write and read counts |
| I2-012 | Ten-bit write-read rejects the read header after repeated START | Return `ADDRESS_NACK`, full requested write count and zero read count |
| I2-013 | A target NACKs a write data byte after ACKing earlier data bytes. The adapter knows the exact ACKed count and cleanup succeeds | Return `DATA_NACK` with `write_count` equal to the number of ACKed data bytes and `read_count = 0` |
| I2-014 | I²C arbitration is lost with a confirmed prefix | Return `ARBITRATION_LOST` with confirmed contiguous counts; do not generate STOP, extra clocks or a bus clear |
| I2-015 | Ten-bit I²C write-read | After the repeated START, send only the ten-bit read header, not the low address byte again |
| I2-016 | I²C probe after clock budget is accepted | Use seven-bit or ten-bit address-sequence timing in the deadline check |
| I2-017 | I²C stretch at `stretch_ms`, above it within the tolerance window, or above the upper bound, with time left before the operation cutoff | Tolerate the first, either continue or abort the second, and abort the third with `BUS_TIMEOUT` after safe cleanup |
| I2-018 | I²C target holds SDA low after successful reset | Report safe controller cleanup, not guaranteed physical-bus idle |
| I2-019 | I²C target holds SDA or SCL low and `BUS_BUSY` repeats | The adapter keeps returning `BUS_BUSY` and does not generate a bus clear |
| I2-020 | With `operation_ms = 1000` and `stretch_ms = 100`, the adapter's cutoff occurs 10 ms into a stretch | Abort with `BUS_TIMEOUT` if cleanup is safe, otherwise return `INTERNAL`; prepare the response within `operation_ms` |
| I2-021 | A read-only request receives `DATA_NACK` with `write_count = 0xffff` | Reject as an invalid response; no write phase was active |
| I2-022 | I²C STOP cannot complete after a transfer times out; the adapter releases both drives | Return `BUS_TIMEOUT` if the adapter verifies that the old operation cannot resume, even if the target still holds the bus. Return `INTERNAL` and inhibit if the old operation could resume |
| I2-023 | Address is NACKed, then an attempted STOP fails, but a safe state is reached | Return `ADDRESS_NACK`, the first failure; return `INTERNAL` if a safe state is not reached |
| I2-024 | A two-byte read ACKs its first byte, then times out before the second; cleanup is safe | Return `BUS_TIMEOUT` and the one reliable byte. No later NACK of the ACKed byte is required |
| I2-025 | I²C failure occurs before START is sent | Do not attempt STOP; return the applicable pre-START status and establish a safe controller state |
| I2-026 | A supported seven-bit write-read of four bytes each uses 100 kHz, `operation_ms = 10` and a cutoff 0.5 ms after END; no contention, delay or failure occurs, and the target ACKs the address and written bytes | Reject the adapter's timing configuration as nonconformant: 90 address and data clock cycles alone require 0.90 ms before cleanup and response preparation, despite the adapter's final read NACK |
| I2-027 | A valid read, or supported write-read, runs within advertised limits with no contention, target-induced delay, target-generated NACK, fault or USB suspend | Complete before the cutoff; the adapter's NACK of the final read byte does not exclude the transfer from the cutoff guarantee |
| I2-028 | With `stretch_ms = 10` and ample time before cutoff, the adapter drives SCL low for 5 ms, then the target stretches for 7 ms. SCL goes high before another 7 ms stretch | Allow both stretches. Exclude the adapter's own low time and measure each stretch separately |
| I2-029 | Before the initial START, SCL stays low for 30 ms until cutoff with `stretch_ms = 10`. Cleanup is safe | Wait past 10 ms without sending START. At cutoff return `BUS_BUSY` with zero counts, not `BUS_TIMEOUT` |
| I2-030 | A successful I²C write confirms three data bytes after the address | `counter_tx_bytes` increases by three; address and R/W bytes are excluded |
| I2-031 | A successful I²C read returns four bytes | `counter_rx_bytes` increases by four; address and NACK activity are excluded |
| I2-032 | A valid I²C clock request asks for exactly 1,000,000 Hz, and the adapter supports completing transfers at that rate | Accept the request when all other clock checks pass, and return 1,000,000 Hz in the OK response |
| I2-033 | A seven-bit target has target bit 15 clear and is outside `0x08` to `0x77` | Return `INVALID` with zero counts and no bus activity |
| I2-034 | A request uses target bit 15 for a valid ten-bit address, but feature bit 0 is clear | Return `UNSUPPORTED` with zero counts and no bus activity |
| I2-035 | An otherwise valid write-read request has numeric `write_count` in `1..0xfffe` and positive numeric `read_count`, but feature bit 1 is clear. Separately use `read_count=0xffff` with feature bit 3 set and bit 1 clear | Return `UNSUPPORTED` with zero counts and no bus activity. A write sentinel with positive read count is instead invalid (I2-046) |
| I2-036 | A request has zero write and read counts, but feature bit 2 is clear | Return `UNSUPPORTED` with zero counts and no bus activity |
| I2-037 | A numeric `write_count` exceeds `max_write`, or a numeric `read_count` exceeds `max_read`, while the complete message fits `max_message_size` | Return `LIMIT` with zero counts and no bus activity. Neither request sentinel is a numeric over-limit count |
| I2-038 | I²C clock request asks for 0 Hz, or for a rate greater than 1,000,000 Hz, including a rate the adapter cannot produce | Return `INVALID`; preserve the previous `clock_hz` |
| I2-039 | I²C INFO advertises limits or a committed clock that fail the timing inequality | Reject INFO during host discovery; exclude that channel |
| I2-040 | A target NACKs a data byte during an active write. The adapter detects the data NACK but cannot determine how many data bytes were ACKed. Cleanup succeeds | Return `DATA_NACK` with `write_count = 0xffff` and `read_count = 0`; add no bytes to `counter_tx_bytes` |
| I2-041 | An I²C clock request asks for 100 kHz and receives an `OK` response reporting 200 kHz | Treat the response as a transport failure |
| I2-042 | Otherwise valid INFO sets feature bit 3 with `max_read=1`; separately supply valid INFO with bits 1, 2, 3 and 4 independently present or absent | Host excludes the invalid channel before bus activity. Valid combinations are accepted without requiring bit 1 or bit 2 merely because bit 3 or bit 4 is set |
| I2-043 | Valid count-prefixed reads use zero, one and multiple numeric write bytes, within INFO limits and with all required features; target acknowledges and returns a valid Count | Each request completes as one transaction. Positive writes precede one repeated START; zero writes start with address-read. No intermediate STOP, replacement read, splitting or extra clocks |
| I2-044 | Valid standalone and positive-write count-prefixed forms independently lack feature bit 3 or, for the positive-write form, bit 1. Separately use a valid ten-bit form without bit 0 | Return `UNSUPPORTED` with zero counts and no bus activity. Feature bit 1 is not required for the standalone form; all required features permit execution when other checks pass |
| I2-045 | A valid seven-bit read-direction probe independently has feature bit 4 present or absent, while bits 2 and 3 vary | Bit 4 alone enables this probe. Without it return `UNSUPPORTED`, zero counts and no bus activity; neither bit 2 nor bit 3 substitutes for it |
| I2-046 | A 10-byte transfer uses `write_count=0xffff` with numeric `read_count` in `1..0xfffe`, or with `read_count=0xffff`. Test feature bits present and absent separately | Return `INVALID` with zero counts and no bus activity, before any missing-feature check. Neither form requests a numeric write of 65,535 bytes |
| I2-047 | A read-direction probe carries payload bytes; separately give an invalid write-sentinel combination payload bytes or set reserved target bits | Return `MALFORMED` with zero counts and no bus activity, before `INVALID` or `UNSUPPORTED`. All write-sentinel forms have a 10-byte request length |
| I2-048 | A correctly sized read-direction probe uses a seven-bit target outside `0x08..0x77`, or a ten-bit target with reserved bits clear; test feature bit 4 present and absent | Return `INVALID` with zero counts and no bus activity, even when the probe feature is absent |
| I2-049 | Sentinel requests combine duplicate sequence, malformed length/reserved fields, invalid count combinations, missing features and over-limit numeric write counts. Isolate each first-matching validation step in a separate variation | Apply the general validation order: `DUPLICATE`, then `MALFORMED`, then `INVALID`, then `UNSUPPORTED`, then numeric `LIMIT`. Every rejection has zero counts and no bus activity |
| I2-050 | Count-prefixed reads return Count 1, 32, 33 and 255 with sufficient capacity and timing, no contention or faults, and acknowledged addresses/writes | Return `OK`, full numeric write count and `read_count=N+1`; message length is `10+N+1`. ACK Count and preceding data, NACK the final data byte, then STOP. No 32-byte restriction, truncation or extra data clocks |
| I2-051 | Target returns Count 0; the preceding numeric write, if any, completed and cleanup is safe | NACK Count, generate STOP if still controlling the bus, clock no data bytes, and return `COUNT_ERROR` with full numeric write count, `read_count=1` and the zero Count byte |
| I2-052 | With feature bit 3 and `max_read` in `2..255`, target returns `N=max_read-1`, then in a separate request `N=max_read` | Exact capacity succeeds with `read_count=max_read`. One above capacity NACKs Count, clocks no data, and returns `COUNT_ERROR` with `read_count=1` after safe cleanup; no truncation |
| I2-053 | Invalid Count is reliably received, but subsequent cleanup cannot guarantee that the operation stopped and cannot resume or that adapter drives are released | Return `INTERNAL`, not `COUNT_ERROR`, with full numeric write count, `read_count=1` and Count. Publish inhibition for every dependent channel before response preparation |
| I2-054 | A valid Count is reliably received; an execution fault occurs before any data byte or after a reliable prefix, with safe cleanup | Return the applicable first execution error, full numeric write count and Count plus only the contiguous reliable data prefix. `read_count` is at most `N+1` and `max_read`; no invented or skipped bytes |
| I2-055 | An execution fault occurs before Count is reliably received; separately inject an active-write data NACK with unknown confirmed write progress | Return no Count or read data. Apply ordinary I²C error counts and status; unknown active-write progress can use response `write_count=0xffff`, but never when any Count/read byte is returned |
| I2-056 | Host receives otherwise correlated count-prefixed responses with a read sentinel, `OK` without Count or with data length inconsistent with Count, an overlong error prefix, invalid Count with `OK`, or a returned Count paired with unknown/incomplete write progress | Reject each invalid response as a transport failure; preserve unknown completion and do not retry or accept fabricated data. An execution error before Count with zero read count is not invalid merely because Count is absent |
| I2-057 | A valid Count=255 response contains 256 received bytes; `max_read>=256`, `max_message_size>=266`, and timing permits it | Reassemble the 266-byte message over five channel frames with payload lengths 60, 60, 60, 60 and 26. Return Count plus all 255 data bytes; add no sixth frame or sentinel-sized buffer |
| I2-058 | Validate INFO and clocks for the largest supported count-prefixed forms and read-direction probes; instrument arithmetic and buffer bounds | Use `min(256,max_read)` including Count and numeric write counts in the timing inequality. A read-direction probe has zero data counts, one address byte and two conditions. No timing calculation or allocation treats either sentinel as 65,535 bytes |
| I2-059 | After START, cutoff occurs before/during Count, during data, or during STOP of a count-prefixed read; test each phase with safe and unsafe cleanup | Prepare the applicable response within `operation_ms`. Executing cutoff gives `BUS_TIMEOUT` after safe cleanup or `INTERNAL` otherwise; preserve an earlier Count error or other first failure subject to the unsafe override, and return only reliable bytes |
| I2-060 | USB suspends before or during execution of a count-prefixed read or read-direction probe; separately suspend with a prepared response | Preserve an unstarted request and remaining deadline. Executing work does not pause or gain time; abort follows first-failure and safe-state rules. Preserve prepared responses until resume unless the session ends |
| I2-061 | Explicitly requested read-direction probe receives address ACK or NACK; target and adapter permit safe STOP | Send START, seven-bit address with R/W=1 and STOP, with no data-byte clocks. Return `OK` for ACK or `ADDRESS_NACK` for NACK, zero counts and no data |
| I2-062 | Read-direction probe waits for a busy bus until cutoff; separately loses arbitration after START with safe cleanup | Before START return `BUS_BUSY`, zero counts and no transaction increment. After arbitration loss return `ARBITRATION_LOST`, zero counts and no data; generate no STOP, extra clocks or bus clear |
| I2-063 | Host receives a read-direction probe API call, an empty ordinary read, or a failed/unsupported operation; test each caller intent separately | Submit a read-direction probe only for explicit intent and advertised support. Do not reinterpret an empty read, scan addresses, issue speculative probes or perform a fallback read |
| I2-064 | Count-prefixed read prepares `OK`, safe `COUNT_ERROR` or another execution-error response; overlap INFO reads with preparation and separately prevent USB delivery | Add reliable returned bytes, including Count, to RX only at response preparation. Safe `COUNT_ERROR` increments faults once; state is 0, or MAY be 1 if committed clock or routing cannot be confirmed. Unsafe shared hardware overrides state. Delivery failure does not undo prepared counters |
| I2-065 | Read-direction probe reaches START, succeeds or fails after START; separately fail acquisition before START | Increment transactions once when START is sent, including failed probes after START. Change neither byte counter; failed acquisition increments no transaction. Prepared execution faults follow the ordinary fault-counter rules |
| I2-066 | Count-prefixed reads and read-direction probes share a controller with another channel; test serialization, resource cutoff and an unsafe hardware event | Preserve each transaction boundary without activity on another bus. Resource cutoff gives `RESOURCE_BUSY` before execution; unsafe shared hardware inhibits all dependent channels, including a waiting request |
| I2-067 | A count-prefixed read or read-direction probe may execute, but the response is lost, invalid or mismatched; then establish a new USB session | Report unknown completion, never replay automatically, and do not use matching INFO alone to recover. Reuse only after the documented new-session and stale-traffic conditions; channel reset or reopening alone is insufficient |
| I2-068 | A synchronized channel with no transport failure needs reset after a count-prefixed read or read-direction probe; reset succeeds and INFO is verified | Reset restores controller safety and preserves the session ID and committed clock. It does not clear counters; controls increment once at execution entry. Reset neither undoes peripheral effects nor resolves unknown completion, and is not authorized after transport failure |
| I2-069 | A sentinel request is rejected before execution for malformed fields, invalid form, missing features or numeric limits | Return the applicable validation status with zero counts and no data or bus activity. Increment no transaction, byte or fault counter; do not substitute target-side `COUNT_ERROR` for a local rejection |
| I2-070 | Address is NACKed, or a preceding numeric write gets a data NACK, before Count; test seven-bit and supported ten-bit addressing separately | Return `ADDRESS_NACK` or `DATA_NACK` under ordinary I²C error rules, with zero read count and no Count. Preserve confirmed write progress and safe cleanup; ten-bit reads use the defined repeated-START address sequence |

**I2-042 to I2-070 common conditions.** Use validated Identity and INFO, a
synchronized active session, one tracked request on a ready channel, and a
nonzero sequence different from the last answered sequence unless the case
tests those checks. Requests fit `max_message_size`, use command `0x20`, have
the exact form-specific length and a valid target unless stated otherwise.
Enable all required capabilities except the one under test, and keep numeric
counts within limits except in limit/precedence cases. Use new sequences for
independent stimuli. Expand every feature, count, phase and fault variation
into a separate suffixed case with requirements and profile assignments.

**Sentinel observation.** Link each expanded case to the transfer, Count,
probe and supporting requirement rows above. Apply integrated selection to
all applicable bus-operation and failure cases; host-only response injection
uses a controlled fake. Use authorized known-safe peripherals or fixtures,
never a scan of unknown targets. Record USB and bus traces for integrated
runs, including address direction, ACK/NACK, clock count and STOP boundaries.
Instrument reliable-progress knowledge, response preparation, counter
publication and safe-state fencing where a trace alone cannot establish them.
For I2-059 and I2-060, inject events at the stated phase; failure to produce
the event is `skip`, not `not_applicable`. These cases are planned coverage,
not executed tests or hardware evidence.

**I2-013 and I2-040 test method.** Use controller instrumentation or a
controlled fake to establish what progress the adapter can determine. A bus
trace alone shows which bytes were ACKed, not whether the adapter knows the
count.

### SPI

| ID | Case | Expected behavior |
| --- | --- | --- |
| SP-001 | SPI INFO has `max_exchange = 1`, `max_write = 1`, `max_read = 1`, `min_hz = 1000`, `operation_ms = 1` | Reject INFO: one byte needs at least 8 ms of nominal clocking |
| SP-002 | SPI INFO has `max_exchange = 1`, `max_write = 1`, `max_read = 1`, `min_hz = 1000`, `operation_ms = 8` | The nominal inequality passes; the adapter must still meet the cutoff and cleanup requirements |
| SP-003 | SPI receives command `0x41` with a valid clock payload | Process it as the clock command |
| SP-004 | SPI receives command `0x42` with an empty command payload | Process it as the reset command |
| SP-005 | SPI clock request and OK/error response lengths | Request and OK are 14 message bytes; error is 10 message bytes |
| SP-006 | A valid SPI INFO advertises `max_hz`, and controller-rate discovery has established that the adapter supports `max_hz`; the clock ceiling reaches `max_hz`, but OK returns a lower rate | Reject the response because the adapter must select the highest supported rate at or below the ceiling. Test intermediate optimality separately against controller rates |
| SP-007 | SPI reset request and response lengths | Request and response are exactly 10 message bytes |
| SP-008 | SPI execution fault with reliable receive prefix | Return the prefix as exactly `read_count`; report `write_count` only for confirmed write bytes |
| SP-009 | SPI write progress is unknown | Use `0xffff` only for an active write with unknown confirmed progress |
| SP-010 | SPI exchange returns when `read_count < write_count` in full duplex | Retain only requested reliable receive positions; discard later receive samples |
| SP-011 | An otherwise valid SPI request fits `max_message_size` but exceeds `max_write` or `max_read` | Return `LIMIT` with zero counts and no select assertion. For oversized messages, see LC-038 |
| SP-012 | SPI mode is not advertised | Return `UNSUPPORTED` before select assertion |
| SP-013 | SPI chip-select index is unknown | Return `INVALID` before select assertion |
| SP-014 | SPI select assertion fails before the first 8 clocks | Return no reliable receive bytes and `read_count = 0` |
| SP-015 | SPI exchange fails after the final byte is reliably sampled | Return the received prefix. If the required safe state is ultimately established, report the first failure as `BUS_TIMEOUT` or `BUS_ERROR`, as applicable; otherwise return `INTERNAL` |
| SP-016 | Four-wire SPI read-only exchange transmits fill | Do not increment `write_count`; retain only reliable received bytes. Three-wire reads release the shared line instead (SP-048) |
| SP-017 | SPI request has both counts zero | Return `INVALID` before select assertion |
| SP-018 | An otherwise valid half-duplex SPI request fits `max_message_size`. Both counts are nonzero and within their individual limits, but their sum exceeds `max_exchange` | Return `LIMIT` with zero counts and no select assertion. For oversized messages, see LC-038 |
| SP-019 | SPI mode 0, 1, 2 or 3 | Use the specified idle level and sample edge; present MOSI on the opposite edge, except for the first CPHA-0 bit before the first edge; one byte has eight complete cycles |
| SP-020 | SPI select setup, hold and inter-byte gaps vary by board while the advertised timing requirements are met | The host does not require continuous clocks. Board-specific timing remains subject to the cutoff and response-preparation deadline |
| SP-021 | SPI target polarity bit does not match the selected line's bit in committed `cs_polarity_mask` | Return `UNSUPPORTED` before select assertion, including when automatic select is disabled |
| SP-022 | SPI exchange times out; the clock has stopped and all selects are inactive, but the exchange may still resume | Return `INTERNAL` and inhibit the channel, not `BUS_TIMEOUT` |
| SP-023 | A full-duplex request asks to write and read four bytes. A `BUS_TIMEOUT` response returns three reliable read bytes but reports only two bytes written | Reject as a transport failure: clocking the three read bytes also clocked three requested write bytes |
| SP-024 | SPI mode 0 | First MOSI bit is valid before the first rising edge; later bits are presented on falling edges and sampled on rising edges |
| SP-025 | SPI mode 1 | MOSI bits are presented on rising edges and sampled on falling edges |
| SP-026 | SPI mode 2 | First MOSI bit is valid before the first falling edge; later bits are presented on rising edges and sampled on falling edges |
| SP-027 | SPI mode 3 | MOSI bits are presented on falling edges and sampled on rising edges |
| SP-028 | SPI clock ceiling equals `min_hz` | Accept the request and return `min_hz`; reject only ceilings below `min_hz` |
| SP-029 | A supported one-byte SPI exchange uses `min_hz = 1000`, `operation_ms = 100` and a cutoff 4 ms after END; no contention, delay or failure occurs | Reject the adapter's timing configuration as nonconformant: clocking one byte alone requires 8 ms before cleanup and response preparation |
| SP-030 | Abort mid-cycle with CPOL 0, SCK high and select active | Stop clocking and release select before SCK falls to idle. No further edge occurs while selected |
| SP-031 | Abort mid-cycle with CPOL 1, SCK low and select active | Stop clocking and release select before SCK rises to idle. No further edge occurs while selected |
| SP-032 | A successful four-wire SPI read-only exchange clocks four `fill` bytes | `counter_tx_bytes` does not change; `counter_rx_bytes` increases by four |
| SP-033 | A successful full-duplex SPI exchange writes four bytes and requests two receive bytes | `counter_tx_bytes` increases by four. `counter_rx_bytes` increases by two, excluding the two received samples the exchange throws away |
| SP-034 | Run independent host cases with ceilings of 4 MHz and 6 MHz. In each case, pre-command INFO shows `min_hz` 1 MHz, `clock_hz` 4 MHz and `max_hz` 8 MHz. Inject an otherwise valid `OK` response reporting 2 MHz without a session change | Treat each response as a transport failure. The known 4 MHz rate fits both ceilings; the 4 MHz request must preserve it |
| SP-035 | `SET_CONFIG` has a wrong request length, including the earlier 11-byte polarity form, reserved settings bits, a nonzero header count or a nonzero request target. Separately inject responses with wrong length, counts, correlation or payload | Device: `MALFORMED` before execution, zero counts and no pin changes, including when a feature is absent. Host: reject invalid responses as transport failures. Requests/OK are 15 bytes with five payload bytes; errors are 10 |
| SP-036 | `SET_CONFIG` requests a polarity bit at or above `cs_count`, or word delay `0xff`; separately combine an invalid parameter with an absent feature | Return `INVALID` before execution or setting/pin changes, including when the feature is absent; malformed length, headers or reserved settings bits take precedence |
| SP-037 | An otherwise valid `SET_CONFIG` changes board-fixed polarity without bit 0, sets an unsupported settings bit, or requests a positive unsupported delay; vary each feature independently and keep all other fields valid | Return `UNSUPPORTED`, not `UNKNOWN_COMMAND`, with zero counts, no payload and no setting/pin changes. A timing-budget violation does not override the missing feature |
| SP-038 | `SET_CONFIG` runs with each configuration feature independently present or absent, including all five absent and board-fixed active-high polarity. Preserve the fixed mask, clear unsupported settings bits and use zero unsupported delays | The complete request can succeed when otherwise valid; no optional feature is required merely to recognize the command. Supported fields can change independently. Unsupported word delay is zero in the response but remains `0xff` in INFO |
| SP-039 | `SET_CONFIG` changes polarity, both settings bits and both delays together, including replacing prior nonzero fields with zero. Separately make any one requested field malformed, invalid, unsupported or over budget | Success replaces all fields atomically. Any rejection leaves every field unchanged; zero is an explicit value, not “keep previous”. INFO readers see the complete old or new configuration, never a mixture; simultaneous physical pin changes are not promised |
| SP-040 | Valid supported configuration runs in state 3 before a clock command; separately send otherwise valid configuration on a synchronized inhibited channel | Success in state 3 preserves state 3 and the committed clock; a subsequent valid exchange gets `CLOCK_NOT_SET`. Inhibition produces `CONTROLLER_INHIBITED` without execution unless an earlier validation check rejects it |
| SP-041 | A valid configuration returns `OK`; overlap INFO reads with commitment and read again after success | INFO is a coherent before/after snapshot and publishes accepted settings before the response. The host verifies session, state, unchanged clock and committed settings before exchanging; unsupported word-delay encoding follows SP-038 |
| SP-042 | Configuration response is lost, malformed or mismatched, including after settings may have changed | Completion remains unknown. Do not retry automatically or reuse the channel based on INFO; require a new session and exclusion of old traffic after transport failure |
| SP-043 | Configuration begins execution, then fails during controller setup or application of settings | Previous committed settings remain in INFO. With safe cleanup return the first applicable `BUS_TIMEOUT` or `BUS_ERROR`; otherwise `INTERNAL`. Restore previous settings before later bus work; inhibit where required, and verify INFO before resuming |
| SP-044 | SPI channel reset follows committed nondefault settings, including a shared-hardware unsafe event during reset; separately inject post-reset INFO with a changed retained setting | Successful reset preserves/restores clock and all committed settings, not session defaults; after an unsafe event it restores them again before success. Host verifies expected session/state, clock, polarity, select/three-wire settings and both delays; mismatches leave the channel unused. State 3 still requires a clock command before exchanges. Other affected channels still need their own reset |
| SP-045 | A new USB session follows nondefault SPI settings | Identity and INFO publish the same new adapter session ID under the session reuse rules; counters clear. Restore board-default polarity, automatic select enabled, three-wire disabled and zero delays, with `0xff` for unsupported word delay |
| SP-046 | Explicitly change supported polarity while no exchange is active; then exchange using each advertised select with matching target polarity | New inactive/active levels follow `(~asserted_mask XOR cs_polarity_mask) AND valid_cs_mask`. Configuration generates no clocks or intentional selection under the new polarity; record electrically observable level changes |
| SP-047 | Disable automatic select, perform valid exchanges, then enable it again; separately use invalid select indices or mismatched target polarity while disabled | While disabled every adapter-controlled select stays driven inactive, not tristated, and data/clock operations continue. Normal select behavior returns when enabled. Selection and polarity validation still applies; no select retention across requests |
| SP-048 | Three-wire write-only, read-only and half-duplex write-read with nonzero `fill`; test advertised modes and bit orders on a known shared pin | Write phase drives the pin; read phase releases it before the first read edge and ignores `fill`. Write-read uses one select interval and no extra turnaround/dummy clocks; return the reliable read prefix |
| SP-049 | Three-wire exchange has both counts nonzero and full duplex selected; separately combine it with an unsupported mode | Return `INVALID` before bus activity, even when the mode is unsupported. Bit 12 is irrelevant when only one count is nonzero |
| SP-050 | Three-wire exchange completes, fails or is aborted with controller/DMA work pending | Release the shared line before response preparation. For safe errors stop clocking, release adapter-controlled select, then restore SCK idle without another selected edge. If required safety cannot be guaranteed, return `INTERNAL`; external select/target drive is not guaranteed |
| SP-051 | Accepted word delay is zero or positive; test multi-byte and one-byte exchanges and a half-duplex write-to-read boundary | Every inter-word interval meets the requested minimum with SCK at CPOL; select remains asserted unless disabled. Include the phase boundary, exclude the final byte, and add no clocks |
| SP-052 | Accepted post-transfer delay is zero or positive, with automatic select enabled and disabled; separately abort before the wait completes | Normal completion waits after the last byte with SCK at CPOL, before select release and `OK` preparation, even when select is disabled. On abort skip remaining requested waits and clean up within the deadline |
| SP-053 | An otherwise valid supported `SET_CONFIG` violates the necessary delay timing inequality, or passes it but cannot meet the cutoff guarantee including setup/scheduling/cleanup | Return `LIMIT` before execution and leave the complete configuration unchanged. Use non-wrapping arithmetic, `B=min(max_exchange,max_write+max_read)` and unsupported word delay as zero; do not shorten delays or split exchanges |
| SP-054 | USB suspends during unstarted or executing configuration, or during an exchange delay | Preserve an unstarted request and remaining deadline. Executing work never pauses or gains time; an abort follows first-failure and safe-state rules. Preserve prepared responses until resume unless the session ends |
| SP-055 | Shared SPI controller alternates between channels with different committed settings, including three-wire mode and delays where supported | Each exchange uses its own channel's clock, routing and settings without activity on another bus. Switching or resetting one channel does not overwrite another's committed settings |
| SP-056 | INFO has configuration reserved bits, unsupported active settings, polarity bits outside `cs_count`, inconsistent word-delay sentinel or nonzero unsupported post-transfer delay | Host rejects that channel's INFO before using settings; other valid channels remain usable |
| SP-057 | `SET_CONFIG` requests post-transfer values 0 and 65535 and supported word-delay values 0 and 254, with valid polarity/settings; separately request `0xff` or a budget violation | Boundary values can succeed when the full timing guarantee permits them, without rounding down. `0xff` is `INVALID`; a valid supported value over budget is `LIMIT`. Neither rejection changes any committed field |
| SP-058 | `SET_CONFIG` changes several fields and is rejected, succeeds, or fails after execution begins; observe counters before execution and before/after response preparation | Rejection increments no control/transaction/byte counter. Execution increments controls once for the whole command, not per field, and increments neither transactions nor bytes. Prepared faults `0x13`–`0x15` increment faults once even if delivery fails; success adds no second control increment |
| SP-059 | Receive earlier draft commands `0x44`, `0x45` and `0x46`; separately use the last answered sequence or a wrong command-specific length within `max_message_size` | Return `UNKNOWN_COMMAND` before length checks, zero counts and no payload or setting/pin changes. A duplicate sequence instead gives `DUPLICATE`. No control, transaction or byte counter increments, and no implicit conversion to `SET_CONFIG` |
| SP-060 | Otherwise valid SPI INFO has `operation_ms = 1`, `min_hz = 1000000`, `max_write = max_read = max_exchange = 2` and both delay features. With `word_delay_us = 10`, test `post_transfer_delay_us` 973, 974 and 975. Then clear the word-delay feature, set `word_delay_us = 0xff` and test 984 and 985 | Host accepts 973 and 974, and rejects 975 as invalid INFO, even though the clock-only check passes. Without word delay, treat `0xff` as zero: accept 984 and reject 985. A rejected INFO excludes only that channel. Acceptance does not prove that the adapter meets its cutoff |
| SP-061 | With automatic select disabled, abort an exchange mid-cycle. Test SCK stopped at idle and away from idle, for CPOL 0 and 1 | Stop clocking, then restore SCK to CPOL. This adds no edge if SCK was already idle, otherwise exactly one. Adapter-controlled selects stay inactive throughout |
| SP-062 | With automatic select disabled, run two exchanges with the same CPOL, then one with the opposite CPOL. Between exchanges, send a clock command and a `SET_CONFIG` that keeps automatic select disabled | Same CPOL: the only SCK edges are data clocks. Opposite CPOL: exactly one extra edge, before the first data clock. The clock and configuration commands generate no SCK edges |

**SP-035 to SP-062 common conditions.** Use a validated SPI INFO snapshot and
one tracked request at a time. Unless a case says otherwise, the channel is
ready, the session remains active, the stream is synchronized, and requests
fit `max_message_size`, are at least 10 bytes, use an assigned command and a
nonzero sequence different from the last answered sequence. Make each injected
request valid except for the fault being tested. Set capabilities and committed
settings to each case's stated preconditions. A failed validation check does
not authorize an exchange or a speculative probe.

**SPI configuration applicability and observation.** Expand each field,
feature, boundary, mode, bit order and failure variation into separate cases
using the test-case fields above. Run host response/INFO validation against a
controlled fake and device behavior against a fake model or instrumented
firmware, according to the profile. Electrical cases require known-safe wiring
and explicit fixture authorization for polarity changes and select disable;
never apply them to unknown peripherals. A model cannot establish physical
pin behavior. Use USB and bus traces for integrated runs, and instrumentation
for atomic commitment, shared-pin release, queued DMA and first-failure ordering.
Record skip/inconclusive results where those events cannot be established.

For SP-051, measure from each word's last clock edge to the next word's first
edge. For SP-052, observe the final byte, SCK idle, wait, select release where
enabled, and response preparation. A one-byte exchange has no inter-word wait.
Positive waits are minimums, not exact latency promises. For SP-053 and SP-057,
check immediately below, at and above the necessary timing bound where
representable; equality alone does not prove sufficient setup/cutoff margin.
These are planned scenarios, not executed coverage.

### USB sessions and ownership

| ID | Case | Expected behavior |
| --- | --- | --- |
| US-001 | USB suspend while a response is ready | Preserve the session and hold the response until resume, unless the session ends |
| US-002 | USB suspend while 5 ms remains on `operation_ms` | The remaining 5 ms is preserved across suspend, except for time spent executing, cleaning up or preparing the response during suspend |
| US-003 | The adapter's cutoff occurs during I²C acquisition before START; cleanup is safe | Prepare `BUS_BUSY` within `operation_ms`; preserve it until resume or discard it if the session ends |
| US-004 | The adapter's cutoff occurs during SPI select setup or exchange; cleanup is safe | Prepare `BUS_TIMEOUT` within `operation_ms`; preserve it until resume or discard it if the session ends |
| US-005 | Safety cannot be established after an operation is stopped at the cutoff | Publish state 1 and prepare `INTERNAL` within `operation_ms` |
| US-006 | Accepted `SET_INTERFACE` selects the already-active alternate setting | End the USB session exactly as for a setting change |
| US-007 | Accepted `SET_CONFIGURATION` selects the current configuration | End the USB session exactly as for a configuration change |
| US-009 | USB reset with an old controller completion pending | Invalidate old work; the late completion must not affect the new session |
| US-010 | USB reset with a request running and another still queued in the host | The adapter abandons the running request and never answers it. If the queued request arrives after configuration, the adapter handles it as a new-session request. The host uses the channel only once such writes can no longer arrive |
| US-011 | USB session end clears counters | Clear every counter, sequence history and partial frame; do not carry prepared work across the session |
| US-012 | Repeated suspend occurs during an operation | Apply the same rule to each suspend; active work never pauses and never gains time from resume |
| US-013 | Suspend occurs while waiting for a shared resource before execution | Preserve the request and remaining deadline; do not return `RESOURCE_BUSY` merely because suspend entered |
| US-014 | Suspend occurs while an executing I²C request waits for a free bus, and the adapter aborts it | Prepare `BUS_BUSY` with zero counts if cleanup is safe, otherwise `INTERNAL` |
| US-015 | Suspend causes an I²C transfer after START to be aborted | Prepare `BUS_TIMEOUT` if safe cleanup succeeds |
| US-016 | Suspend causes SPI select setup or exchange to be aborted | Prepare `BUS_TIMEOUT` if safe cleanup succeeds |
| US-017 | Suspend occurs after complete-frame acceptance but before validation starts execution | Preserve the unstarted request and resume validation or processing after resume; do not report `BUS_TIMEOUT` before execution begins |
| US-018 | Suspend occurs during validation of a complete request and the session remains active | Preserve the unstarted request and remaining deadline. Resume validation on USB resume; discard only if the normal validation rules require it |
| US-026 | One USB reset while powered, followed by configuration and an INFO read | `session_id` differs from the preceding session; stop all channels and repeat discovery |
| US-027 | Two channels report different nonzero `session_id` values during discovery | Repeat discovery; do not send Output |
| US-028 | Powered adapter starts a new session | Every channel INFO reports one nonzero `session_id` that differs from the preceding session |
| US-034 | `CLOCK_NOT_SET` after the host set the clock in its expected session | That request did not run; treat a session change as possible, stop all channels and repeat discovery |
| US-037 | Adapter restarts unexpectedly while it remains powered | A new session begins with a different `session_id` and startup channel state |
| US-042 | A transfer sent before a USB reset reaches a channel in state 3 after it | Return `CLOCK_NOT_SET` without bus activity |
| US-043 | Two session changes occur between INFO reads and `session_id` is unchanged | The equal value does not prove that the session is the same |
| US-044 | One USB reset followed by `SET_CONFIGURATION` | `session_id` differs from the value before the reset |
| US-046 | Session changes while old Input is buffered and a write is still queued | Do not use the channel until the write can no longer arrive; do not take the old Input for a new response |
| US-047 | A clock command sent before a USB reset reaches a channel in state 3 after it | The adapter runs it like any other, and the state becomes 0 |
| US-048 | Initial `SET_CONFIGURATION` configures the interface, or one USB reset is followed by initial configuration | Start exactly one session for that configuration; do not end it because of the same request |
| US-049 | A session change is detected while requests on other channels are unresolved and old Input is buffered | Stop all channels, report unresolved requests as completion unknown, and exclude old traffic before using the new session |
| US-050 | INFO shows unexpected state 3 after a clock was set in the host's expected session | Treat a session change as possible, stop all channels and repeat discovery |
| US-051 | A new owner reopens the interface after a crash; the earlier request or response may still arrive, and INFO has the same `session_id` | Do not use the affected stream based on rediscovery or matching INFO; establish a new session with old traffic excluded, or refuse to use it |
| US-052 | A host has exclusive ownership, establishes a new session, but cannot exclude an earlier queued write or buffered response | Do not use the affected stream until old traffic is excluded |
| US-053 | A new owner has exclusive ownership, has excluded stale traffic and knows the last `seq` on a synchronized channel or knows it was unused this session | After discovery and any required recovery, the owner may continue in this session. Its first request, including any recovery command, uses a nonzero `seq` different from the preceding request's if there was one |
| US-054 | An executing operation continues during suspend | Count its execution, including any wait for a free I²C bus, and its cleanup and response preparation time toward `operation_ms`; preserve any prepared response until resume |
| US-055 | A complete request is accepted, retained unstarted, and USB suspends with 5 ms remaining | Preserve the request, channel busy state and 5 ms deadline; resume validation after resume without `BUS_TIMEOUT` solely from suspend |
| US-056 | Suspend occurs after a partial Output message has been accepted and the session remains active | Preserve the assembly state, channel boundary and remaining reports until resume |
| US-057 | Output has arrived but is unprocessed, and a response is partly sent, when the session ends | Send no old response and publish no old state, clock or counters in the new session; the first request in the new session gets only its own response |
| US-058 | Suspend causes an executing clock or channel reset command to be aborted. No other failure occurred first. Test each command | Prepare `BUS_TIMEOUT` with zero counts if cleanup is safe, otherwise `INTERNAL`. `INTERNAL` leaves state 1. With `BUS_TIMEOUT`, a reset leaves state 1; a clock command keeps the previous committed clock and state, or MAY use state 1 if that clock or routing can't be confirmed |

### Clock and recovery

| ID | Case | Expected behavior |
| --- | --- | --- |
| RC-001 | Reset enters execution, establishes the safe state and verifies the committed clock and SPI settings where applicable | Increment `counter_controls` once at execution entry; publish state 0, or state 3 if no clock command has succeeded in this session, then return `OK`. Success adds no second control increment; other counters remain unchanged absent their defined events |
| RC-002 | Successful reset completes and INFO has a changed `session_id` | Do not rely on the reset result for the new session; stop all channels, mark unresolved work unknown and restart discovery |
| RC-004 | Reset execution cannot restore or verify the clock, but the adapter establishes the protocol's required safe state | Publish state 1 and return `BUS_ERROR` with zero counts. If safe state cannot be established, return `INTERNAL` instead |
| RC-005 | Clock or reset enters execution and prepares a response with status `0x13`, `0x14` or `0x15` | Increment `counter_controls` when execution begins and `counter_faults` when the fault response is prepared, whether or not USB delivers that response |
| RC-006 | Host has an I²C or SPI operation with unknown completion | Do not replay. After a transport failure, send nothing on the channel until a new session; after a valid `INTERNAL`, a channel reset can be sent |
| RC-007 | Reset enters execution when `counter_controls` is `0xffff`, with no other control execution | The control counter wraps to zero at execution entry and remains zero on completion, whether reset succeeds or fails |
| RC-008 | Inhibited channel receives a reset that cannot be attempted safely | Return `CONTROLLER_INHIBITED` without executing the reset; the channel remains inhibited |
| RC-009 | Reset fails after execution begins and prepares a fault response in the same session | Publish state 1 before the error response; increment `counter_controls` once at execution entry and `counter_faults` once at response preparation. Do not add another control increment at completion |
| RC-010 | Reset reaches its execution cutoff | Publish state 1; return `BUS_TIMEOUT` if cleanup is safe, otherwise `INTERNAL` |
| RC-011 | The host response deadline expires without a valid response to an outstanding request | Stop sending on that channel, including channel reset. Report completion unknown without replay and require a new USB session before reuse. An earlier backend read timeout (LC-066) or a valid `BUS_TIMEOUT` response alone does not trigger this recovery |
| RC-012 | System Reset report `0x02` receives action `0x01` | Accept when the status stage completes, then detach, restart and reattach in a new session |
| RC-013 | Status stage does not complete, for example because a new SETUP packet arrives | Discard the pending reboot; handle any independent session end normally |
| RC-014 | System Reset report `0x02` receives action `0x00` or another reserved action | Stall the write; no reboot, state change or session end |
| RC-015 | System Reset report `0x02` receives wrong length or nonzero reserved bytes | Stall the write and start no reboot |
| RC-016 | Adapter reattaches after a reboot | Start the new session with status `Ready` |
| RC-017 | System Reset status has a reserved value or nonzero reserved bytes | Reject the status report; infer nothing about the reboot |
| RC-020 | System reboot write completes | Treat it as acceptance only; keep unresolved operations unknown and wait for a new session |
| RC-023 | Interface-wide transport failure (endpoint halt or unidentifiable bad Input report) while other channels are active | Stop Output on every channel immediately; do not wait for or continue using other channels before establishing a new USB session |
| RC-024 | Channel reset fails while another channel still works | The working channel can continue; the failed one is not used until it recovers |
| RC-026 | System reboot is accepted while a channel reset executes | Abort the reset and discard its response; the new session clears all old counters and does not publish the old reset result |
| RC-028 | Another System Reset write arrives after acceptance | Stall it; the reboot neither restarts nor extends |
| RC-029 | Discovery after a reboot returns an unsupported signature or version | Reject the interface |
| RC-032 | Safe bus cleanup fails during a system reboot | Continue the reboot; the channel starts the new session in state 1 if it is still unsafe |
| RC-033 | Channel reset returns `RESOURCE_BUSY` | The reset did not run; a new attempt uses a different `seq` |
| RC-034 | Channel reset before any clock command in the session | Restore the clock that firmware selected at the start of the session |
| RC-035 | Healthy channel after reboot | Starts in state 3; the earlier clock command does not satisfy the new session's clock requirement, even if the startup rate is the same |
| RC-036 | A channel starts inhibited after reboot. A reset succeeds, then a clock command succeeds, with no intervening faults | Observe `1 → 2 → 3` through reset execution and completion. Bus work remains unavailable until the clock command publishes state 0 |
| RC-038 | An otherwise valid, non-duplicate transfer or exchange reaches a channel in state 3 | Return `CLOCK_NOT_SET` with zero counts; no bus activity |
| RC-039 | First clock command selects the rate INFO already reports | Accept it and publish state 0 |
| RC-042 | INFO read during a state, clock or session change | Return one consistent snapshot, never a mix of old and new values |
| RC-043 | Channel reset while in state 3 | Execute it; on success return `OK` and publish state 3 |
| RC-044 | Inhibited channel in a new session receives a transfer | Return `CONTROLLER_INHIBITED`, which takes precedence over `CLOCK_NOT_SET` |
| RC-045 | Clock or reset response contains `CLOCK_NOT_SET` | Reject as invalid status applicability |
| RC-047 | A channel reset succeeds while INFO still reports state 2, and no independent unsafe condition arises | Publish state 0 if the clock was set in this session, otherwise state 3, before making the `OK` response available |
| RC-049 | Status stage completes and the adapter accepts reboot | Change report `0x02` status to `Rebooting` between acceptance and detach; all successful reads during that interval return that status |
| RC-050 | System Reset write may have been accepted but its completion is unknown | Do not repeat the reboot write in the same session |
| RC-051 | An adapter returns after reboot but its identity as the intended adapter cannot be established | Do not use it |
| RC-052 | Discovery keeps seeing inconsistent sessions, or the adapter does not return after reboot | Stop after the finite discovery time limit or reboot wait, respectively |
| RC-053 | System Reset occurs while the USB host and path remain operational | The host USB stack registers removal of the pre-reboot device before enumerating the returning device; an application notification is not required |
| RC-054 | A complete short-header or zero-`seq` request reaches the processing deadline | Discard it, send no response and count it once in `counter_discards`; a later valid request is processed normally |
| RC-055 | A channel reset reaches its execution cutoff while INFO reports state 2 and cleanup succeeds | Publish state 1 before making the `BUS_TIMEOUT` response available |
| RC-056 | An exclusively owning host is authorized to reboot after a channel response is lost, and no earlier System Reset write can still arrive or has uncertain acceptance in this session | Stop channel Output and permit System Reset; keep unresolved requests completion unknown and exclude old traffic before using the new session |
| RC-057 | An earlier System Reset write may still arrive, or its acceptance is uncertain in the current session | Do not issue another System Reset write; wait for a new session or use another recovery method |
| RC-058 | An exclusively owning new host is authorized to reboot after a previous owner crashed; earlier channel traffic is uncertain but no earlier System Reset write can still arrive or has uncertain acceptance in this session | Permit System Reset without using the affected stream; keep unresolved requests completion unknown and exclude old traffic before using the new session |
| RC-059 | The host's own policy does not permit a recovery reboot | Do not issue System Reset; OHBP itself provides no host authorization |
| RC-060 | A reboot write has uncertain acceptance and an independent USB reset starts a new session | Do not replay the write automatically. A new reboot requires rediscovery, exclusive ownership, policy authorization, stopped channel Output and confirmation that no earlier reboot write can arrive |
| RC-061 | A valid System Reset data stage completes, but its USB status stage has not completed | The reboot is not accepted yet. Bus work and the session continue, and the adapter does not detach |
| RC-062 | Accepted System Reset status stage completes while a stuck bus prevents cleanup from finishing | Detach, restart and reattach without waiting for the bus |
| RC-063 | A channel reset passes validation and begins execution; no independent unsafe condition arises during recovery | Publish state 2 before attempting recovery; keep it until the final state is ready |
| RC-064 | A channel reset is rejected before execution | Leave the previous INFO state unchanged; never publish state 2 |
| RC-065 | A clock or channel reset prepares a `BUS_TIMEOUT`, `BUS_ERROR` or `INTERNAL` response with no other faults in the session. Controlled INFO reads finish before, overlap, and start after preparation, all before delivery | The first read excludes the fault. The overlapping read returns a consistent before or after snapshot. The last read includes exactly one `counter_faults` increment |

**RC-065 test method.** Repeat with `OK` and a pre-execution rejection such as
`RESOURCE_BUSY` as controls. Neither changes `counter_faults`. Use device-side
instrumentation or a controlled fake to identify the preparation event and
coordinate the reads; a black-box host
cannot necessarily observe that event. Assign the case to the `device` side:
use an instrumented implementation for the `device` profile, and a controlled
fake-peer harness for the `wire` profile. A fake model alone is evidence only
about that model. A host-only profile does not test the adapter's internal
preparation event. Record the implementation and instrumentation used; an
instrumented run does not by itself establish the behavior of an uninstrumented
build.

If a required run cannot observe the event, record a skip or inconclusive result
with the reason; lack of instrumentation alone is not a protocol failure. A
skipped or inconclusive required case still blocks the profile claim.
