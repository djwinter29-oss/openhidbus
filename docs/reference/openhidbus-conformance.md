# OHBP v1 conformance plan

This informative plan maps [v1 requirements](openhidbus-protocol.md) to scenarios
and explains test construction and reporting. The protocol governs any conflict.

This document defines the v1 conformance scenarios and illustrative examples.
They are not an executable suite or evidence by themselves. For conformance evidence,
complete [case construction and independent review](#writing-a-test-case), then
[record required results](#recording-a-run) for the claimed
[profile](#what-a-result-shows).

For recovery cases, record whether old traffic was excluded: a status read does
not prove that earlier requests or responses are gone.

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
| Discovery and INFO | DI-002 to DI-006, DI-014 to DI-016, I2-042 |
| Request forms, features and validation precedence | I2-035, I2-043 to I2-049 |
| Count values, transaction boundaries and cleanup | I2-043, I2-050 to I2-053 |
| Response lengths, partial results and invalid responses | I2-050 to I2-056, I2-069, I2-070 |
| Timing, framing and suspend | I2-057 to I2-060 |
| Read-direction probes and explicit caller intent | I2-045 to I2-048, I2-061 to I2-063, I2-072 |
| State, counters and shared hardware | I2-064 to I2-066, I2-069 |
| Unknown completion and recovery limits | I2-067, I2-068 |

Sentinel claims need fixture, host, device and integrated coverage. Internal
design belongs in the [host](openhidbus-host.md) and
[device](openhidbus-device.md) guides.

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

**Current v1 evidence status.** This document is a scenario catalog, not a run
record. The repository's runnable corpus targets historical OHBP 0.1 and does
not establish v1 conformance. This document reports no completed v1 profile
pass; make no such claim until an approved executable suite has been run and
its results recorded.

**HID compatibility claims.** None of the four profiles establishes HID 1.11
class compliance: v1 deliberately stalls `GET_REPORT(Input)`. A host or
integrated compatibility claim names the tested OS version and backend and
covers discovery, Feature reports, and interrupt channel traffic. Record any
OS-issued or deliberately probed `GET_REPORT(Input)`, its result, and whether
normal traffic continues. Do not generalize that result to another OS or
backend.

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
| `DI` | Host, except `DI-001` and `DI-010`, which test the device; `DI-018` tests host parsing and device report generation | `wire`, plus `host` or `device` to match the side |
| `I2`, `SP` | Device, except host checks of INFO, responses or request preconditions; `both` for end-to-end cases | `wire`, plus `device` or `host` to match the side; `integrated` for applicable bus-operation, configuration, state, counter, timing and failure cases |
| `US`, `RC` | Set for each case | `wire` where a fake peer can exercise the case, plus `host` or `device` to match the side; `integrated` for USB reset, removal and reboot, and for applicable state, counter, timing and failure cases |

**Integrated selection.** Require every applicable I²C and SPI transfer,
configuration, electrical, state, counter, timing and failure variation,
including sentinels. Reset-only or fake-peer runs cannot establish this profile.
Trace USB and the bus on the actual combination, and instrument events that a
trace cannot show.

**Wire selection for `US` and `RC`.** A controlled fake peer can exercise a
case when reports, control transfers, modeled session events and virtual time
decide the result, as in RC-014, RC-038 and US-042. Mark `wire`
`not_applicable`, with the reason, only when the case depends on a real USB
stack, operating system or physical detach, as in RC-053.

**Per variation.** Assign profiles to each variation, not each scenario. A
host-only variation with fabricated INFO or responses may be `not_applicable` to
`integrated`, with a reason; end-to-end variations stay required. Missing
equipment, fault injection or observations mean `skip` or `inconclusive`, not
exemption. Suite approval reviews every assignment and reason.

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
| [Interface and endpoints](openhidbus-protocol.md#interface-and-endpoints) | TR-012, TR-013, TR-016 to TR-018, TR-038, TR-060, TR-062, TR-063 |
| [Report IDs](openhidbus-protocol.md#report-ids), [report descriptor](openhidbus-protocol.md#report-descriptor) and [Feature reports](openhidbus-protocol.md#feature-reports) | TR-007, TR-015, TR-016, TR-018 to TR-020, TR-040, TR-041, TR-045, TR-046, TR-050, TR-060, TR-061, DI-001, DI-005, DI-014 to DI-017 |
| [Frames](openhidbus-protocol.md#frames) | TR-001 to TR-011, TR-022, TR-023, TR-049, TR-051, TR-053 to TR-059, LC-017 |
| [Messages](openhidbus-protocol.md#messages) | LC-014, LC-015, LC-038, LC-043, LC-045 |
| [Requests and responses](openhidbus-protocol.md#requests-and-responses) | TR-065, LC-001 to LC-003, LC-016, LC-061, LC-062, LC-087, LC-089 |
| [Checking a request](openhidbus-protocol.md#checking-a-request) | LC-004 to LC-007, LC-025, LC-038, LC-039, LC-091 to LC-094, LC-096, RC-038, RC-044, RC-054, SP-035 to SP-038, SP-049, SP-053, SP-059 |
| [Status values](openhidbus-protocol.md#status-values) and [valid responses](openhidbus-protocol.md#valid-responses) | LC-019, LC-021, LC-055 to LC-058, LC-090, LC-102, SP-035 to SP-043, SP-049, SP-050 |
| [Sequence numbers](openhidbus-protocol.md#sequence-numbers) | TR-064, TR-066, LC-005, LC-007, LC-008, LC-029, LC-048, LC-053, LC-054, LC-076, LC-087, LC-088, US-053 |
| [Time limits](openhidbus-protocol.md#time-limits) | TR-036, LC-011, LC-013, LC-049, LC-060, LC-063, LC-066, I2-001, SP-051 to SP-054, SP-057 |
| [Transport failures](openhidbus-protocol.md#transport-failures) | TR-006 to TR-011, TR-014, TR-017, TR-024, TR-032, TR-035 to TR-037, TR-043, TR-047, TR-048, TR-052, TR-059, TR-064 to TR-066, LC-098, RC-006, RC-011, RC-023, SP-042 |
| [USB sessions](openhidbus-protocol.md#usb-sessions) | US-006, US-007, US-009 to US-011, US-026, US-027, US-034, US-042, US-043, US-046 to US-053, US-057, LC-037, RC-002, RC-049, RC-056, RC-057, RC-059, RC-060, SP-045, SP-063 to SP-066 |
| [Channel states](openhidbus-protocol.md#channel-states) | LC-024, LC-031, LC-040 to LC-042, LC-050, LC-083 to LC-086, LC-100, LC-101, LC-103, RC-035, RC-036, RC-038, RC-039, RC-044, SP-040, SP-041, SP-043, SP-044, US-053 |
| [Shared hardware](openhidbus-protocol.md#shared-hardware) | LC-018, LC-025, LC-030, LC-032 to LC-035, LC-044, LC-059, LC-083 to LC-086, LC-100, LC-103, SP-044, SP-055 |
| [Suspend and resume](openhidbus-protocol.md#suspend-and-resume) | TR-036, US-001, US-003 to US-005, US-012 to US-014, US-054 to US-056, US-058, US-059, SP-015, SP-054 |
| [Channel reset](openhidbus-protocol.md#channel-reset) | LC-003, LC-083 to LC-086, LC-100, LC-103, RC-001, RC-002, RC-004, RC-005, RC-007 to RC-010, RC-024, RC-026, RC-033, RC-034, RC-043, RC-047, RC-063, RC-064, SP-044, US-053 |
| [Device Identity](openhidbus-protocol.md#device-identity-report-0x01) and [discovery](openhidbus-protocol.md#discovery) | DI-003 to DI-006, DI-009, DI-012, DI-014 to DI-020, US-027, RC-029, RC-052 |
| [System Reset](openhidbus-protocol.md#system-reset-report-0x02) | DI-020, RC-012 to RC-017, RC-020, RC-026, RC-028, RC-032, RC-049, RC-051 to RC-053, RC-056, RC-057, RC-059 to RC-062 |
| [I²C INFO](openhidbus-protocol.md#i²c-info) and [SPI INFO](openhidbus-protocol.md#spi-info) | DI-002, DI-003, DI-010, DI-016, DI-018, DI-019, LC-069, LC-071, LC-073, LC-082, RC-042, SP-001, SP-002, SP-041, SP-045, SP-053, SP-056, SP-060 |
| [Counters](openhidbus-protocol.md#counters), including [I²C](openhidbus-protocol.md#i²c-counter-rules) and [SPI](openhidbus-protocol.md#spi-counter-rules) rules | TR-011, TR-023, TR-049, TR-053 to TR-059, LC-001, LC-004, LC-026, LC-027, LC-033, LC-044, LC-059, LC-073, LC-080, LC-082, LC-095, LC-097, LC-098, RC-001, RC-005, RC-007, RC-009, RC-049, RC-054, RC-065, US-011, I2-002, I2-030, I2-031, I2-040, SP-032, SP-033, SP-058, DI-018 |
| [I²C](openhidbus-protocol.md#i²c) | All `I2` scenarios |
| [I²C transfer forms](openhidbus-protocol.md#i²c-transfer) and [request validation](openhidbus-protocol.md#checking-a-request) | I2-035, I2-043 to I2-049, I2-069 |
| [Count-prefixed read](openhidbus-protocol.md#count-prefixed-read) | I2-042 to I2-044, I2-046, I2-049 to I2-060, I2-064, I2-066 to I2-070 |
| [Read-direction address probe](openhidbus-protocol.md#read-direction-address-probe) | I2-045 to I2-049, I2-058, I2-060 to I2-063, I2-065 to I2-069, I2-072 |
| [I²C timing](openhidbus-protocol.md#i²c-info) and [time limits](openhidbus-protocol.md#time-limits) | I2-057 to I2-060, I2-062, I2-071 |
| [I²C counters](openhidbus-protocol.md#i²c-counter-rules) and [channel states](openhidbus-protocol.md#channel-states) | I2-053, I2-064 to I2-066, I2-069 |
| [Transport failures](openhidbus-protocol.md#transport-failures), [USB sessions](openhidbus-protocol.md#usb-sessions) and [channel reset](openhidbus-protocol.md#channel-reset) | I2-056, I2-060, I2-067, I2-068 |
| [SPI](openhidbus-protocol.md#spi) | All `SP` scenarios |
| [SPI error progress](openhidbus-protocol.md#spi-errors) | SP-008 to SP-010, SP-014, SP-015, SP-023, SP-030, SP-031, SP-061 |
| [SPI configuration](openhidbus-protocol.md#spi-configuration) | SP-035 to SP-047, SP-054, SP-057 to SP-059 |
| [Chip-select polarity and disable](openhidbus-protocol.md#chip-select-polarity-and-disable) | LC-033, LC-044, SP-021, SP-046, SP-047, SP-050, SP-061, SP-062, SP-066, SP-067 |
| [Three-wire mode](openhidbus-protocol.md#three-wire-mode) | SP-048 to SP-050, SP-055 |
| [SPI delays](openhidbus-protocol.md#spi-delays) | SP-038, SP-039, SP-051 to SP-054, SP-057, SP-060 |
| [Security](openhidbus-protocol.md#security) | Malformed input: TR-006 to TR-011, TR-016, DI-002, DI-003, DI-014, DI-016; counter privacy: LC-080 |

## Report and message examples

These examples illustrate encodings.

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
counters/reserved fields. Each has `max_message_size = 1022` and `operation_ms = 1000`.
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
| Wrong length: 11 bytes | `07 00 43 00 00 00 00 00 00 00 01` | `07 00 43 01 00 00 00 00 00 00` |
| Unassigned command `0x44` | `08 00 44 00 00 00 00 00 00 00 01` | `08 00 44 03 00 00 00 00 00 00` |

The first four responses are `OK` and require INFO verification before the
next request on that channel.
The first six requests use `SET_CONFIG`, including every configuration field.
The remaining responses are errors and change no setting. In separate cases,
unsupported fields accept only their fixed values: the INFO polarity mask,
clear unsupported settings bits and zero unsupported delays. Word delay is
zero in a successful response when unsupported; INFO still contains `ff`.

## Scenarios

IDs are stable, so the numbering can have gaps. These IDs were merged into
another scenario and are not reused:

| Use | Instead of |
| --- | --- |
| TR-014 | LC-010 |
| TR-032 | LC-068 |
| TR-035 | TR-025, TR-026, LC-067 |
| LC-019 | LC-009, LC-020 |
| LC-021 | LC-022, LC-023, LC-064, LC-065, RC-045 |
| LC-066 | LC-077 |
| DI-004 | DI-007 |
| US-055 | US-002, US-017, US-018 |
| US-026 | US-044, US-028, US-037 |
| RC-010 | RC-055 |
| RC-057 | RC-050 |
| LC-050 | LC-051, LC-052 |
| LC-080 | LC-081 |
| I2-001 | LC-012 |
| I2-004 | I2-005 |
| SP-003 | SP-004 |
| SP-019 | SP-024, SP-025, SP-026, SP-027 |
| US-014 | US-015, US-016 |
| RC-056 | RC-058 |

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
| TR-014 | Input START, continuation or complete response arrives on an active channel with no outstanding request | Treat it as a transport failure: stop Output on that channel immediately and do not retain the unsolicited data |
| TR-015 | `GET_REPORT(Feature)` requests fewer than 64 data bytes | Stall the request |
| TR-016 | Inject a malformed report ID, length or payload in separate Input and Output cases | Neither interrupt endpoint halts. Check host and adapter behavior separately as described below |
| TR-017 | USB endpoint halt occurs | Stop Output on every channel, discard partial Input, treat unresolved requests as completion unknown and begin a new USB session before further use |
| TR-018 | Control request reads or writes stream data reports | Stall `GET_REPORT(Input)` and `SET_REPORT(Output)` |
| TR-019 | Feature read, a write to Identity or INFO, or an idle or protocol class request | Feature reads return a snapshot; writes to Identity or INFO stall; none of these requests change OHBP state |
| TR-020 | Feature `GET_REPORT` or `SET_REPORT(0x02)` arrives during a multi-second transfer or wedged bus | Answer or complete the status stage promptly on the control endpoint without waiting for active bus work, another channel command or Input delivery |
| TR-022 | Channel has `max_message_size = 60` and receives a 60-byte START without END | Invalid: the message reaches the limit without END. Drop the frame and any partial message |
| TR-023 | Read `counter_discards` before and after the replacement in TR-005, with no other discards | The counter stays unchanged |
| TR-024 | Late Input arrives on a channel after its transport failure, before another request | Ignore it; healthy channels are not affected |
| TR-032 | A failed or timed-out write submitted some or no frames, but provably not END, and nothing remains queued | The request did not start; send a new request whose START replaces any partial message |
| TR-035 | A write fails or times out while END may still be queued or its delivery is uncertain. Separately let a valid response arrive before the host's deadline, and let none arrive | Do not send a replacement. Keep waiting: use the reported outcome of a valid response. Without one by the deadline, treat it as a transport failure, discard partial Input and do not replay |
| TR-036 | No valid response arrives by the host's finite deadline, which allows at least `operation_ms` plus expected USB delivery time, excluding USB suspend | Treat it as a transport failure; do not replay. Also test selective suspend below |
| TR-037 | A channel has stopped Input and Output after an adapter-side transport failure; the session remains active and the adapter is not rebooting | Valid INFO and other advertised Feature reads remain available |
| TR-038 | A response is ready when System Reset is accepted or the session ends | Stop sending the old response; eventual delivery is not required |
| TR-040 | A selected HID backend supplies an Input report ID separately from a 63-byte payload | Reconstruct a 64-byte canonical data report once, then validate byte 0 as the channel report ID |
| TR-041 | A selected HID backend already includes the report ID in its 64-byte buffer | Validate the existing byte 0; do not prepend or remove another byte |
| TR-043 | Some response frames are committed to the IN endpoint, then endpoint queueing fails | Publish the adapter-side transport failure for that channel, stop further Input and Output there, and preserve the per-channel boundary |
| TR-045 | A selected HID backend supplies a Feature report ID separately from a 63-byte payload | Reconstruct a 64-byte canonical Feature report and validate its expected report ID |
| TR-046 | A backend returns neither a canonical 64-byte buffer nor 63 bytes plus a separate ID | Reject the report before framing or correlation |
| TR-047 | A host backend closes the handle or reports confirmed disconnect while requests are outstanding | Treat every dependent request as completion unknown, stop use of the old handle and recover through a new session |
| TR-048 | The backend reports an Input queue overflow while responses on channels A and B may be outstanding | Report both outcomes as unknown, attempt INFO reads and do not retry either request automatically |
| TR-049 | A valid START creates a partial message, then a continuation with an invalid fragment index arrives | Discard the offending frame and partial message; increment `counter_discards` by two, once for the frame and once for the partial message |
| TR-050 | `GET_REPORT(Feature)` requests more than 64 bytes | Return exactly 64 bytes without treating the extra requested length as part of the Feature report |
| TR-051 | A sender sends a short fragment after a controlled prior message contained a distinctive pattern; use instrumentation or another controlled method to track whether old data reaches unused bytes | No old data is left in the unused bytes. Nonzero freshly generated padding is allowed; matching byte values alone do not prove old data was retained |
| TR-052 | The host's deadline expires while a response is ready but delayed, with no adapter-side transport failure or session change | Report unknown completion and attempt an INFO read; do not retry or reset automatically. A host timeout alone does not require the adapter to publish state 1; discard a late response while no request is outstanding |
| TR-053 | On a ready channel, send START for a valid two-frame request. In separate runs, inject a short Output report with that channel's ID or a 64-byte Output report with an unknown ID. Then send the original END continuation | The adapter drops the injected report without responding and preserves the partial request. With no contention or faults, it executes the original request exactly once and returns one `OK` response. The short report adds one to `counter_discards`; the unknown ID changes no counter |
| TR-054 | An Output frame sets any reserved bit in `frame_flags` | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-055 | An Output frame has `fragment_length` 0, or 61 or greater | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-056 | An Output frame without END has `fragment_length` 1 to 59. Test it as a START and as a continuation | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-057 | An Output START frame has a nonzero `fragment_index` | Drop the frame and an in-progress partial message if present; no response; increment `counter_discards` once for the frame and once for the partial message, if present |
| TR-058 | An Output continuation has no previously started message | Drop the frame without a response; increment `counter_discards` once; wait for START |
| TR-059 | Output ordering fails while the adapter holds a partial Output message on a channel. One more Output report then arrives, with no other discards | `counter_discards` increases by one, for the later report only. The cleared partial message is not counted |
| TR-060 | Read the adapter's device, configuration, interface, endpoint and report descriptors at each supported speed | One HID interface with class, subclass and protocol `0x03`, `0x00`, `0x00`; one interrupt OUT and one interrupt IN endpoint with `wMaxPacketSize` 64; `bInterval` 1 at full speed or 1 to 4 at high speed; exactly one application collection with Usage Page `0xFF4F` and Usage `0x4842`; every report is 64 bytes including its ID, and no reserved report ID is declared |
| TR-061 | `GET_REPORT(Feature)` or `SET_REPORT(Feature)` names an ID that is not an advertised Feature report, including a channel data report ID. Separately send a 64-byte `SET_REPORT` to `0x02` whose first byte is not `0x02` | Stall each request with no other effect: no reboot, state change or session end |
| TR-062 | Leave a channel response committed or waiting for interrupt IN delivery, request `GET_REPORT(Input)` for that channel report ID, then read the interrupt response and complete a subsequent valid request | Stall the control request without changing channel state, counters or response ordering. Deliver the pending frame exactly once on interrupt IN, then complete the subsequent exchange normally |
| TR-063 | On each claimed OS/backend, use the normal host API for Feature reads and channel traffic; separately probe `GET_REPORT(Input)` only if that stack exposes a safe way to issue it | The host uses control transfers only for Feature reports and interrupt endpoints for channel traffic. Record the OS, backend, probe method and observed result of any deliberate control request. A stall or a successful interrupt exchange does not establish uniform HID class-client behavior on other OS/backend combinations |
| TR-064 | Request A times out. The caller requests B with a different `seq`, then A's delayed response arrives while B is outstanding | Reject A's response as a mismatch and report a transport failure with B's completion unknown. Do not retry B automatically, even if its response may arrive later |
| TR-065 | Request A is still executing after the host times out; INFO reports state 0. The caller requests B while A remains busy | Drop B's Output while busy without replying to B. The host does not treat state 0 as proof that A finished; absent a valid B response or earlier transport failure, B can time out |
| TR-066 | A controlled backend retains an earlier valid response until a later request reuses the same `seq`, `cmd` and `target`; both possible responses are byte-identical and valid for that request | Recognize that the host cannot distinguish the responses from these bytes. Neither caller authorization nor a matching INFO snapshot establishes synchronization or proves the earlier outcome |

**TR-018 injected requests (`wire`, `device`).** Issue each control request
separately against an advertised data report ID and verify the stall. For
`device`, also run a USB HID compliance tool and record its name, version and
results separately. Report any objection to the [deliberate Input
stall](openhidbus-protocol.md#interface-and-endpoints) with the profile claim.
Passing TR-018 does not establish HID compliance.

**Passive discovery observation (`host`, `integrated`).** This is supplemental
evidence, not a TR-018 pass criterion. Trace discovery without injecting
requests. Record whether the OS issued `GET_REPORT(Input)`, the control
transfer result if issued, and the discovery outcome. If a complete trace
shows no request, record `not issued`, not successful discovery after a
stall. If the trace cannot establish this, record `inconclusive`.

**TR-016 test method.**

- **Input:** The host treats invalid Input as a transport failure (TR-006 to TR-010).
- **Output:** The adapter drops invalid frames without a response (TR-003,
  TR-053 to TR-058) and applies request validation to complete messages
  (LC-004 to LC-006).

**TR-036 selective suspend (`wire`, `host`).** Keep the computer awake and
the session unchanged. With a response prepared and 5 ms left on the host
timer, suspend USB for 20 ms. Record suspend, resume and delivery times.
Use virtual time for `wire` and verified USB events for `host`.

- Deliver a valid response 3 ms after resume. The host accepts it without
  replay or timeout, even though the original wall-clock deadline passed.
- In a separate run, withhold the response. The host reports a transport
  failure after the remaining 5 ms of active time, not during suspend or
  after a fresh full budget. Completion is unknown; do not replay.
- In a third run, never resume USB. The response deadline stays paused. At the
  host's documented total wait limit, the host reports a transport failure with
  completion unknown and does not replay. Set a short limit for this run. Do not
  count on remote wakeup, even if the adapter supports it.

These runs assume a backend that can observe USB suspend. A backend that
[cannot](openhidbus-host.md#sending-requests) either shows that it prevents
suspend while a request is outstanding, or accepts the response in the first run
and reports the failure in the other two at its total wait limit.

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
| LC-001 | Output arrives while the request is executing or before its final response frame is committed to the IN endpoint | Discard it without response or later execution; each dropped report adds one to `counter_discards` |
| LC-002 | Output arrives after the host validated the complete response, before firmware handles the IN-complete event | Accept it as the next request |
| LC-003 | Complete channel-reset request arrives during an active bus transaction | Discard it without aborting the transaction or executing the reset later |
| LC-004 | Complete request with a short header, or zero `seq` in one or more frames where supported, then a valid request after `operation_ms` in an adapter-side test | Discard the first request without execution or a response, and add one to `counter_discards`; process the second normally |
| LC-005 | Remembered `seq` and malformed command data | Return `DUPLICATE` before command-specific validation |
| LC-006 | Unknown command and otherwise malformed command data | Return `UNKNOWN_COMMAND` before command-specific validation |
| LC-007 | A non-duplicate request receives a pre-execution rejection, then its `seq` is reused | Remember the rejected request's `seq`; return `DUPLICATE` for the reuse |
| LC-008 | Host receives `DUPLICATE` for a request sequence used earlier | This copy did not execute; the earlier request may have |
| LC-011 | Request waits for a shared resource until the adapter's cutoff | Return `RESOURCE_BUSY` with zero counts; do not start the command; leave INFO state unchanged and prepare the response within `operation_ms` |
| LC-013 | SPI request has entered execution but times out before attempting select assertion | Return `BUS_TIMEOUT` with zero progress if safe cleanup is established |
| LC-014 | Clock or reset response uses a nonzero request `target` | Echo `target` unchanged in the response |
| LC-015 | Request status field is nonzero | Ignore it for execution; a valid request executes normally |
| LC-016 | A response is ready while its channel is inhibited | Do not delay it solely because the channel is inhibited |
| LC-017 | Interleave frames of two multi-frame requests on independent channels using the same `seq` | Reassemble each request separately and match each response to its channel |
| LC-018 | Shared hardware becomes unsafe, including when a dependent channel has a prepared response that would normally leave it operational | Publish state 1 for every dependent channel; the prepared response does not restore state 0. Unrelated channels continue. For the reset-response first-frame overlap, see LC-083 |
| LC-019 | Response differs from its request in channel, `seq`, `cmd` or `target`, or breaks a status, length, count or data rule. Include a clock or reset response with a different `target` | Treat it as a transport failure: stop Output on that channel and report any outstanding completion as unknown |
| LC-021 | A clock, reset or `SET_CONFIG` response, otherwise valid with zero counts and no data, has a status that does not apply to the command. Test separately: any I²C-only status on SPI; `ADDRESS_NACK` or `DATA_NACK` on I²C clock; `CLOCK_NOT_SET` on clock, reset or `SET_CONFIG`; `LIMIT` on either clock; `UNSUPPORTED` on SPI clock; and `INVALID`, `UNSUPPORTED` or `LIMIT` on either reset | Treat it as a transport failure, not a bus result |
| LC-024 | A transfer or clock request returns `INTERNAL` on a synchronized stream. Attempt a channel reset with no independent unsafe event or transport failure | Do not replay the original operation. Inhibit bus work throughout recovery. Check `1 → 2 → 0` on success with a clock set, `1 → 2 → 3` on success without one, and `1 → 2 → 1` on execution failure. A pre-execution rejection leaves state 1 without publishing state 2. For a new shared fault see LC-085, LC-086 and LC-100 |
| LC-025 | Shared resource becomes unsafe while a request waits for it | Return `CONTROLLER_INHIBITED` with zero counts before bus setup |
| LC-026 | Channel reset and existing counters | Keep every counter value; increment only for confirmed events |
| LC-027 | An execution fault response is prepared but lost in transport, or transport fails without a fault response | Increment `counter_faults` once in the first case and not at all in the second; pre-execution rejections and `BUS_BUSY` also do not count |
| LC-029 | `seq` 1 follows `seq` `0xffff` | Accept the request normally |
| LC-030 | Channel shares an unsafe resource and is reset while another dependent channel is still unsafe | The reset does not succeed; every dependent channel remains inhibited |
| LC-031 | Inhibited channel with intact stream receives a valid transfer or clock command | Return `CONTROLLER_INHIBITED` without execution |
| LC-032 | Shared controller switches from channel A at 100 kHz to B at 400 kHz and back | A's next transfer uses its routing and 100 kHz; B's committed clock stays at 400 kHz |
| LC-033 | Ready channel A's shared-controller setup fails because its committed clock, routing or SPI settings cannot be confirmed; cleanup is safe and shared hardware remains safe | Return `BUS_ERROR` with zero counts and state 0 or 1. Apply the setup checks below |
| LC-034 | Shared SPI controller cannot verify selected mode while committed clock, routing and SPI settings remain verified | No select assertion; zero progress, state 0 and `BUS_ERROR` after safe cleanup, otherwise `INTERNAL` |
| LC-035 | Shared controller setup is stopped at the adapter's cutoff or by suspend; safe state reached, committed clock, routing and any SPI settings confirmed | Return `BUS_TIMEOUT` with zero counts and state 0; prepare the response within `operation_ms` |
| LC-037 | Routine clock command succeeds but its next INFO read shows a different `session_id` | Do not rely on the clock result for the new session; stop all channels, mark unresolved work unknown and restart discovery |
| LC-038 | Request payload exceeds `max_write` and also pushes message length above `max_message_size` | Discard during reassembly without a response; `LIMIT` applies only when the message fits `max_message_size` |
| LC-039 | Clock request has nonzero `write_count` and `0 Hz` parameter | Return `MALFORMED` before parameter validation |
| LC-040 | Clock command fails and the previous rate is restored and verified | Return `BUS_TIMEOUT` or `BUS_ERROR`; leave INFO state (0 or 3) and the committed clock unchanged |
| LC-041 | Clock command fails and the previous rate or, on SPI, the committed settings cannot be verified; no shared hardware has become unsafe | Return `BUS_TIMEOUT` or `BUS_ERROR` with state unchanged or 1; use `INTERNAL` and state 1 if safety cannot be established |
| LC-042 | Transfer returns `BUS_TIMEOUT`, `BUS_ERROR` or an I²C bus status after safe cleanup with clock, routing and any SPI settings verified | INFO state is 0; the channel accepts the next request |
| LC-043 | Ordinary numeric-count I²C transfer or SPI exchange returns `OK` with a short count, even though the message length matches its returned `read_count` | Reject the response as a transport failure, not a successful partial operation. Count-prefixed reads and read-direction probes use their own response-count rules |
| LC-044 | Ready channel's shared-controller setup times out; cleanup is safe and shared hardware remains safe, but the committed clock, routing or SPI settings cannot be verified | Return `BUS_TIMEOUT` with zero counts and state 0 or 1. Apply the setup checks below |
| LC-045 | A clock response has the correct length for `OK`, `BUS_TIMEOUT`, or `BUS_ERROR`, but one count is nonzero | Reject it as a transport failure |
| LC-048 | An adapter answers three otherwise valid requests with sequences 10, 11, 10 in one session | The third request is not a duplicate of the first: only 11 is remembered |
| LC-049 | A response-bearing request is interrupted by session end, accepted System Reset or an adapter-side transport failure that prevents its response before `operation_ms` | The old response need not be prepared or delivered |
| LC-050 | A clock or reset returns `OK`, and the host wants to send another request on that channel. INFO then confirms, or separately fails to confirm, the expected session, state and committed clock, plus the retained settings after an SPI reset | Read INFO before the next request. A transfer or exchange may proceed only if INFO confirms these values and a ready state; otherwise wait until the channel is recovered and confirmed. For example, `OK` for a reset does not override a following INFO read that reports state 1 |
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
| LC-063 | An executing request reaches the adapter's cutoff before `operation_ms`; instrument acceptance of END and response preparation | Stop it, perform cleanup and commit preparation of the applicable response no later than `operation_ms` after END acceptance. Measure preparation, not subsequent USB delivery |
| LC-066 | A backend read call times out before the host's full `operation_ms` plus expected USB delivery deadline, while requests are outstanding | Keep the requests outstanding and continue bounded reads; that one call timeout neither declares a transport failure nor releases channel state |
| LC-069 | INFO read overlaps a state and counter commit for a completed command | Return either complete before-snapshot or complete after-snapshot; never mix state, clock and counters |
| LC-071 | A counter update and a state transition occur while an INFO read is copying counters | The reader receives a consistent snapshot from some point during the read, including any valid intermediate snapshot if the events were published separately |
| LC-073 | INFO read overlaps a wrapping counter commit. Test controls/faults/discards from `0xffff` to zero and transactions/TX/RX bytes from `0xffffffff` to zero | Return either the complete pre-wrap or complete post-wrap snapshot; never a mixed generation. No counter saturates |
| LC-076 | In a defensive host test, inject a matching `DUPLICATE` response for the first outstanding request after handover | This request did not run. Preserve any earlier unknown outcome; do not replay it automatically. Use a different nonzero `seq` for the next request. This test does not authorize guessing the previous sequence |
| LC-080 | Compare controlled I²C transfers, and separately SPI exchanges, with the same defined counter events but different payloads, supported device addresses or target settings, and no unrelated events | Counter deltas match the defined events and are the same across each pair. A counter coincidentally equal to a payload, address or target setting is not a failure; these cases alone do not prove privacy for all inputs |
| LC-082 | A channel has a prepared response whose final frame has not been committed; one new Output report arrives on it, with no other discards | Drop the Output without a response, increment `counter_discards` once and preserve the prepared response. INFO reads remain consistent and can reflect the new counter value while the response is pending |
| LC-083 | Shared hardware becomes unsafe after a reset prepares its `OK` response, before the first frame is sent | Channels go to state 1; the prepared `OK` is still sent. See the steps below |
| LC-084 | Shared hardware becomes unsafe after a reset completes, before its response is prepared | Channels stay in state 1; `OK` is still prepared and sent. See the steps below |
| LC-085 | Shared hardware becomes unsafe during a reset, and the reset then recovers it | The reset returns `OK`; other dependent channels stay inhibited. See the steps below |
| LC-086 | Shared hardware becomes unsafe during a reset, and the reset does not recover it before the cutoff | The reset fails; dependent channels stay inhibited. See the steps below |
| LC-087 | On one ready, clocked channel, send three valid bus writes with `seq` 11, 10, 11 without contention, faults or unrelated traffic. Initially no request is outstanding and 11 differs from the last answered sequence. Validate each response before sending the next request. Deliver the final request before firmware handles the IN-complete callback for 10 | Each write executes exactly once and gets one `OK` response. The final 11 is checked against 10, is not discarded as busy and does not receive `DUPLICATE`. Exactly three bus transactions occur, with no extras |
| LC-088 | A new owner can exclude all stale traffic but cannot determine the preceding `seq` on a previously used channel | Do not send a trial request to discover the sequence. A caller-requested first operation can receive `DUPLICATE`, as in US-061 |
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
| LC-101 | A clock, reset or `SET_CONFIG` command returns `OK`, then the following INFO read stalls or times out. Separately let a repeated read succeed, and let every read fail until the host's limit | Keep the `OK` result; do not resend the command or treat the failed read alone as a transport failure. Send no further request on the channel until a read succeeds. If that read shows state 1, send no bus work, but a channel reset is allowed where safe. At the limit, stop reading and leave the channel unused; other channels continue |
| LC-102 | A transfer or exchange response, otherwise valid with zero counts and no data, has a status that does not apply to that form. Test separately: `COUNT_ERROR` on an I²C write, read, write-read and write-direction probe; `DATA_NACK` and `COUNT_ERROR` on a read-direction probe; and `BUS_BUSY`, `ADDRESS_NACK`, `DATA_NACK`, `ARBITRATION_LOST` and `COUNT_ERROR` on an SPI exchange | Treat each as a transport failure with unknown completion, not a bus result; do not retry. For `DATA_NACK` on an ordinary read, see I2-021 |
| LC-103 | On a synchronized state-1 channel, request reset under each board-documented condition for safe attempt, unsafe attempt, and safe-but-occupied shared hardware | If safe to attempt, begin reset and publish state 2. If the board's safety condition prevents starting recovery, return `CONTROLLER_INHIBITED` without execution, control-counter increment or state change. If recovery is safe but shared hardware remains occupied through the cutoff, return `RESOURCE_BUSY` without execution or state change. Record the board, controller and observations supporting each condition |

**LC-033 and LC-044 setup checks.** Expect no I²C START or SPI data clocks.
With automatic select disabled, inject each failure before and after SCK
alignment. Expect one edge only if alignment was reached and SCK differed
from CPOL; otherwise none. Count one SPI transaction at execution entry,
no I²C transaction, no bytes and one fault at response preparation.
In state 1 the next otherwise valid transfer gets `CONTROLLER_INHIBITED`;
in state 0 later bus work uses the committed clock, routing and SPI settings.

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
| DI-003 | Fail each I²C and SPI INFO check separately. With Identity and valid channel A in session 42, give B session 0, session 43 with a nonzero reserved byte, then valid session 43 in independent runs | Invalid INFO excludes only B. Ignore its session ID even when nonzero. Only the valid mismatch restarts discovery before any write (US-027) |
| DI-004 | Device Identity signature or version is unsupported, including `OHB1` version `0x02` with an otherwise valid descriptor | Reject discovery and do not read or use channel INFO |
| DI-005 | Descriptor channel count differs from Identity channel count | Reject the candidate interface before bus access |
| DI-006 | `mcu_name`, `board_name`, firmware version or USB serial differs across candidates | Do not infer protocol compatibility; use signature, version and capabilities |
| DI-009 | Device Identity has a malformed `mcu_name` or `board_name` | Treat that name as unavailable without exposing raw bytes; do not reject an otherwise valid Identity report |
| DI-010 | First INFO read of a channel in a new session, before any command | State is 3, or 1 if the channel is not safe to use; counters are zero |
| DI-012 | Descriptor, signature, version or Identity validation fails | Reject the interface; write nothing to it |
| DI-014 | An Identity, INFO, or System Reset read returns the wrong length or report ID but otherwise plausible fields | Reject the report before interpreting its payload; a bad Identity rejects discovery, bad INFO excludes the channel, and bad reset status does not confirm recovery |
| DI-015 | Adapter reports `OHB1` version `0x01`, but its descriptor omits report `0x02` or gives it another usage | Reject before any Output write |
| DI-016 | A Feature report has the right length and ID but a malformed reserved field, range or arithmetic relation | Reject it before using any dependent field: reject Identity, exclude the affected INFO channel, or treat reset status as unconfirmed |
| DI-017 | An otherwise valid descriptor declares a reserved report ID, skips a channel number, or gives a channel report the wrong type, usage or size. Test each separately | Reject the interface before any Output or Feature write |
| DI-018 | Current-layout 64-byte Device Identity, I²C INFO and SPI INFO vectors use valid, distinguishable values wherever fields permit, including nonzero session IDs and mixed-width counter values (`0x1234`, `0x5678`, `0x12345678`, `0x23456789`, `0x3456789a`, `0x6789`) | Device emits each value at the current table offset with little-endian multi-byte encoding and zero reserved bytes. Host decodes each field exactly; it does not truncate 32-bit counters or combine adjacent 16-bit counters |
| DI-019 | An adapter built before the v1 release can report `OHB1` and version `0x01` with a different layout. Use fixtures generated from repository revision `87f34c89df94e4e91d4d9f487e1ba29b42fb717f`: Identity has names before version (use a printable MCU name); I²C INFO has features before state (set the old address-probe bit); SPI INFO has features before state (advertise mode 0); both INFO layouts use seven `u32` counters. Separately test each INFO parser with a current valid Identity | Reject the pre-release Identity during discovery before reading INFO; independently reject each pre-release INFO under current layout validation before any bus write. Record exact 64-byte fixtures and provenance; do not use the historical 0.1 corpus for these fixtures |
| DI-020 | Discovery is otherwise valid, but report `0x02` returns `Rebooting`. Separately, the read stalls, or returns a reserved status or a nonzero reserved byte, and a later read returns a valid `Ready` | Send no channel Output in either case. For `Rebooting`, wait a finite time for the adapter to return, then restart discovery. For a failed or invalid read, continue only after a valid `Ready`, and stop at the discovery time limit |

### I²C

| ID | Case | Expected behavior |
| --- | --- | --- |
| I2-001 | An executing I²C request waits for a free bus until the cutoff, before START | Return `BUS_BUSY` with zero counts if cleanup is safe; otherwise return `INTERNAL` |
| I2-002 | I²C `BUS_BUSY` before START followed by counter read | `counter_transactions` does not increment for the unsuccessful transfer |
| I2-003 | An I²C clock request is within 1 to 1,000,000 Hz but the adapter cannot produce it, a supported transfer fails the timing inequality at that rate, or the rate cannot meet the cutoff requirement. Test each condition separately | Return `UNSUPPORTED`; preserve the previous `clock_hz` |
| I2-004 | I²C receives command `0x21` with a valid clock payload, and separately `0x22` with no payload | Process them as the clock and reset commands |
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
| I2-016 | After setting and verifying the clock, test supported seven-bit probes in each direction and a supported ten-bit write-direction probe | Use one address byte for seven-bit probes and two for the ten-bit write-direction probe, with two conditions and no data bytes in each timing check |
| I2-017 | I²C stretch at `stretch_ms`, above it within the tolerance window, or above the upper bound, with time left before the operation cutoff | Tolerate the first, either continue or abort the second, and abort the third with `BUS_TIMEOUT` after safe cleanup |
| I2-018 | I²C target holds SDA low after successful reset | Report safe controller cleanup, not guaranteed physical-bus idle |
| I2-019 | I²C target holds SDA or SCL low and `BUS_BUSY` repeats | The adapter keeps returning `BUS_BUSY` and does not generate a bus clear |
| I2-020 | With `operation_ms = 1000` and `stretch_ms = 100`, the adapter's cutoff occurs 10 ms into a stretch | Abort with `BUS_TIMEOUT` if cleanup is safe, otherwise return `INTERNAL`; prepare the response within `operation_ms` |
| I2-021 | An ordinary read-only request receives a matching `DATA_NACK` with zero counts and no payload. Repeat with `write_count = 0xffff` in a separate run | Treat both as transport failures with unknown completion; do not retry. The first isolates the invalid status: there was no write phase. The second also reports impossible unknown write progress |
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
| I2-034 | An otherwise valid transfer that permits ten-bit addressing sets target bit 15, but feature bit 0 is clear. Exclude read-direction probes (I2-048) | Return `UNSUPPORTED` with zero counts and no bus activity |
| I2-035 | An otherwise valid write-read request has numeric `write_count` in `1..0xfffe` and positive numeric `read_count`, but feature bit 1 is clear. Separately use `read_count=0xffff` with feature bit 3 set and bit 1 clear | Return `UNSUPPORTED` with zero counts and no bus activity. A write sentinel with positive read count is instead invalid (I2-046) |
| I2-036 | A request has zero write and read counts, but feature bit 2 is clear | Return `UNSUPPORTED` with zero counts and no bus activity |
| I2-037 | A numeric `write_count` exceeds `max_write`, or a numeric `read_count` exceeds `max_read`, while the complete message fits `max_message_size` | Return `LIMIT` with zero counts and no bus activity. Neither request sentinel is a numeric over-limit count |
| I2-038 | I²C clock request asks for 0 Hz, or for a rate greater than 1,000,000 Hz, including a rate the adapter cannot produce | Return `INVALID`; preserve the previous `clock_hz` |
| I2-039 | I²C INFO advertises limits or a committed clock that fail the timing inequality. Separately, otherwise valid INFO has `clock_hz = 1000000`, `operation_ms = 4295`, `max_write = max_read = 256` and write-read support | Reject the first INFO during host discovery and exclude that channel. Accept the second: `operation_ms * clock_hz` exceeds 32 bits, so a check that wraps would wrongly reject it |
| I2-040 | A target NACKs a data byte during an active write. The adapter detects the data NACK but cannot determine how many data bytes were ACKed. Cleanup succeeds | Return `DATA_NACK` with `write_count = 0xffff` and `read_count = 0`; add no bytes to `counter_tx_bytes` |
| I2-041 | An I²C clock request asks for 100 kHz and receives an `OK` response reporting 200 kHz | Treat the response as a transport failure |
| I2-042 | INFO sets feature bit 3 with `max_read=1`. Separately, valid INFO has bits 1 to 4 independently present or absent | Reject the first channel before bus activity. Accept the others: bits 3 and 4 do not require bit 1 or bit 2 |
| I2-043 | Test seven-bit and supported ten-bit count-prefixed reads with zero, one and several write bytes and a valid Count | Zero write bytes: seven-bit uses START, read address, Count; ten-bit uses START, write header, low address byte, repeated START, read header, Count. With write data, send the full write address and all write bytes before one repeated START and the read address or header. In every case read exactly Count data bytes and end with one STOP, without splitting or extra clocks |
| I2-044 | Standalone form without bit 3; positive-write form without bit 3, then without bit 1; ten-bit form without bit 0 | Return `UNSUPPORTED`. The standalone form does not need bit 1. With all required features, an otherwise valid request runs |
| I2-045 | Seven-bit read-direction probe with bit 4 present or absent, while bits 2 and 3 vary | Only bit 4 enables the probe. Without it, return `UNSUPPORTED` |
| I2-046 | A 10-byte transfer has `write_count=0xffff` and `read_count` in `1..0xfffe`, or `0xffff`, with features present and absent | Return `INVALID`, before any missing-feature check |
| I2-047 | A read-direction probe, or an invalid write-sentinel combination, carries payload bytes or sets reserved target bits | Return `MALFORMED`, before `INVALID` or `UNSUPPORTED`. Every write-sentinel request is 10 bytes |
| I2-048 | A 10-byte read-direction probe targets a seven-bit address outside `0x08..0x77`, or a ten-bit address with reserved bits clear; bit 4 present and absent | Return `INVALID`, even without bit 4 |
| I2-049 | Sentinel requests fail several checks at once: duplicate sequence, length or reserved bits, count combination, missing feature, numeric write limit. Isolate each first match | Return the first match in order: `DUPLICATE`, `MALFORMED`, `INVALID`, `UNSUPPORTED`, then numeric `LIMIT` |
| I2-050 | The target returns Count 1, 32, 33 and 255, with enough capacity and time and no faults | Return `OK` with the full write count, `read_count=N+1` and a message of `10+N+1` bytes. ACK Count and all data except the last byte, NACK that, then STOP. No 32-byte limit, truncation or extra clocks |
| I2-051 | The target returns Count 0 after any write completes; cleanup is safe | NACK Count, send STOP if still controlling the bus, and clock no data. Return `COUNT_ERROR` with the full write count, `read_count=1` and the zero Count byte |
| I2-052 | `max_read` is 2 to 255. The target returns `N=max_read-1`, then in a separate request `N=max_read` | The first succeeds with `read_count=max_read`. For the second, NACK Count, clock no data and return `COUNT_ERROR` with `read_count=1` after safe cleanup; no truncation |
| I2-053 | An invalid Count is received, but cleanup cannot establish the safe state | Publish state 1 on every dependent channel before preparing the response. Return `INTERNAL`, not `COUNT_ERROR`, with the full write count, `read_count=1` and Count |
| I2-054 | After a valid Count, a fault occurs before any data or after some reliable data; cleanup is safe | Return the first execution error, the full write count, and Count plus only the contiguous reliable data. `read_count` is at most `N+1` and `max_read` |
| I2-055 | A fault occurs before Count is reliably received. Separately, a write data NACK occurs with unknown progress | Return no read data, with ordinary I²C error counts and status. Response `write_count=0xffff` is allowed only when no read byte is returned |
| I2-056 | The host receives an otherwise matching response with `read_count=0xffff`; `OK` without Count, or with data that does not match Count; too much data in an error; an invalid Count with `OK`; or Count with unknown or incomplete write progress. Test each separately | Treat each as a transport failure with unknown completion; do not retry or accept the data. An execution error with zero `read_count` is not invalid merely because Count is absent |
| I2-057 | Count=255, with `max_read>=256`, `max_message_size>=266` and enough time | Reassemble 266 bytes from five frames of 60, 60, 60, 60 and 26, and return Count plus 255 data bytes. No sixth frame or sentinel-sized buffer |
| I2-058 | Check INFO and clocks for the largest count-prefixed reads and read-direction probes; instrument arithmetic and buffer bounds | Use `min(256,max_read)`, including Count, and numeric write counts. A read-direction probe has zero data counts, one address byte and two conditions. Never treat a sentinel as 65,535 bytes |
| I2-059 | After START, the cutoff occurs before or during Count, during data, or during STOP of a count-prefixed read, with safe and unsafe cleanup | Prepare the response within `operation_ms`: `BUS_TIMEOUT` after safe cleanup, otherwise `INTERNAL`. An earlier Count error or other first failure takes priority over `BUS_TIMEOUT`. Return only reliable bytes |
| I2-060 | USB suspends before or during a sentinel request, or with its response prepared | Keep an unstarted request and its remaining time. Executing work neither pauses nor gains time, and an abort follows the first-failure and safe-state rules. Keep a prepared response until resume unless the session ends |
| I2-061 | A read-direction probe gets an address ACK or NACK and STOP completes. Separately, after ACK hold SDA low through the STOP attempt. Test an early STOP error, cutoff first and unconfirmed cleanup | With completed STOP return `OK` for ACK or `ADDRESS_NACK` for NACK. With blocked STOP and safe adapter release return `BUS_ERROR` for the early error or `BUS_TIMEOUT` for cutoff first. If adapter safety is unconfirmed return `INTERNAL` and state 1. If address NACK is the first failure, retain `ADDRESS_NACK` after a later STOP failure when safe state is reached. Always zero counts and no data. No data clocks, fallback read or bus clear |
| I2-062 | A read-direction probe waits for a busy bus until cutoff. Separately, it loses arbitration after START; cleanup is safe | First: `BUS_BUSY`, with no transaction counted. Second: `ARBITRATION_LOST`, with no STOP, extra clocks or bus clear. Both have zero counts and no data |
| I2-063 | A caller asks the host for a read-direction probe, including as part of an address scan, or for an empty ordinary read; separately, an operation fails or is unsupported | Send a probe only for an explicit request with advertised support. Never reinterpret an empty read or fall back to a read |
| I2-064 | A count-prefixed read prepares `OK`, safe `COUNT_ERROR` or another execution error. Overlap INFO reads, and separately prevent USB delivery | Add returned bytes, including Count, to RX only at preparation. `COUNT_ERROR` adds one fault and leaves state 0, or MAY leave state 1 if the clock or routing cannot be confirmed; unsafe shared hardware overrides this. Failed delivery does not undo counters |
| I2-065 | A read-direction probe reaches START and then succeeds or fails; separately, acquisition fails before START | Count one transaction at START and none for failed acquisition. Byte counters do not change. Prepared faults count as usual |
| I2-066 | Start overlapping sentinel requests on channels sharing one controller. Instrument controller entry/exit; separately test the resource cutoff and an unsafe event | Never execute two controller operations at once or interleave transaction activity across channels. A waiting request may execute only after acquiring the controller; a cutoff before acquisition gives `RESOURCE_BUSY` before execution. Keep each transaction whole with no activity on the other bus. Unsafe hardware inhibits every dependent channel, including one with a waiting request |
| I2-067 | A sentinel request may have run, but its response is lost, invalid or mismatched; then a new session starts | Report unknown completion and never replay automatically. Matching INFO, a channel reset or reopening does not prove the earlier outcome or exclude old traffic |
| I2-068 | After a sentinel request, a synchronized channel with no transport failure is reset successfully, and INFO is verified | Reset restores controller safety, keeps the session ID, clock and counters, and adds one control at execution entry. It does not undo peripheral effects or resolve an unknown outcome |
| I2-069 | A sentinel request is rejected before execution for malformed fields, invalid form, missing features or numeric limits | Return the matching status, never `COUNT_ERROR`. No transaction, byte or fault counter changes |
| I2-070 | The address is NACKed, or a preceding write gets a data NACK, before Count; test seven-bit and ten-bit addresses | Return `ADDRESS_NACK` or `DATA_NACK` with zero `read_count`, no Count and any confirmed write progress, after safe cleanup. Ten-bit reads use the repeated-START address sequence |
| I2-071 | With `stretch_ms = 0`, a target holds SCL low after START for a long time but releases it before the cutoff. Separately hold SCL low until the cutoff | The first transfer continues; no separate stretch limit ends it. The second returns `BUS_TIMEOUT` if cleanup is safe, otherwise `INTERNAL`, within `operation_ms` |
| I2-072 | A read-direction probe is ACKed, STOP is blocked and cleanup is safe, leaving state 0. Keep SDA low through a write to another address and a successful channel reset. After reset `OK`, verify fresh INFO shows the same session, state 0 and the retained clock before a second write. Both writes reach the acquisition cutoff with safe cleanup. Release SDA before a third write. Use a new `seq` for each request | Both blocked writes return `BUS_BUSY` with zero counts and no START. Neither reset nor ready INFO proves the bus is free. The third write runs normally. The adapter never clocks SCL to free the bus |

**I2-042 to I2-070 common conditions.** Sentinel requests are count-prefixed
reads and read-direction probes. Unless the case tests these checks, use
validated Identity and INFO, a synchronized active session, one tracked request
on a ready channel, and a nonzero sequence different from the last answered one.
Requests use command `0x20`, fit `max_message_size`, and have the exact length
for their form, a valid target, all required features and numeric counts within
limits. `MALFORMED`, `INVALID`, `UNSUPPORTED`, `LIMIT` and the other
pre-execution statuses must occur before execution, with zero counts, no data
and no bus activity. Use a new sequence for each stimulus, and a separate
suffixed case for each feature, count, phase and fault variation.

**Sentinel observation.** Inject host-only responses with a controlled fake. Use
authorized, known-safe peripherals or fixtures for these cases. In integrated
runs, trace address direction, ACK/NACK, clock count and STOP
boundaries. Use instrumentation where a trace cannot show reliable progress,
response preparation, counter publication or safe-state fencing. For I2-059 and
I2-060, inject events at the stated phase; failure to produce the event is
`skip`, not `not_applicable`.

**I2-013 and I2-040 test method.** Use controller instrumentation or a
controlled fake to establish what progress the adapter can determine. A bus
trace alone shows which bytes were ACKed, not whether the adapter knows the
count.

### SPI

| ID | Case | Expected behavior |
| --- | --- | --- |
| SP-001 | SPI INFO has `max_exchange = 1`, `max_write = 1`, `max_read = 1`, `min_hz = 1000`, `operation_ms = 1` | Reject INFO: one byte needs at least 8 ms of nominal clocking |
| SP-002 | SPI INFO has `max_exchange = 1`, `max_write = 1`, `max_read = 1`, `min_hz = 1000`, `operation_ms = 8` | The nominal inequality passes; the adapter must still meet the cutoff and cleanup requirements |
| SP-003 | SPI receives command `0x41` with a valid clock payload, and separately `0x42` with no payload | Process them as the clock and reset commands |
| SP-005 | SPI clock request and OK/error response lengths | Request and OK are 14 message bytes; error is 10 message bytes |
| SP-006 | A valid SPI INFO advertises `max_hz`, and controller-rate discovery has established that the adapter supports `max_hz`; the clock ceiling reaches `max_hz`, but OK returns a lower rate | Reject the response because the adapter must select the highest supported rate at or below the ceiling. Test intermediate optimality separately against controller rates |
| SP-007 | SPI reset request and response lengths | Request and response are exactly 10 message bytes |
| SP-008 | SPI execution fault with reliable receive prefix | Return the prefix as exactly `read_count`; report `write_count` only for confirmed write bytes |
| SP-009 | SPI write progress is unknown | Use `0xffff` only for an active write with unknown confirmed progress |
| SP-010 | SPI exchange returns when `read_count < write_count` in full duplex | Retain only requested reliable receive positions; discard later receive samples |
| SP-011 | An otherwise valid SPI request fits `max_message_size` but exceeds `max_write` or `max_read` | Return `LIMIT` with zero counts and no select assertion. For oversized messages, see LC-038 |
| SP-012 | SPI mode is not advertised | Return `UNSUPPORTED` before select assertion |
| SP-013 | SPI chip-select index is unknown | Return `INVALID` before select assertion |
| SP-014 | SPI select assertion fails before the eighth data sampling edge of the first byte | Return no reliable receive bytes and `read_count = 0` |
| SP-015 | SPI exchange fails after the final byte is reliably sampled | Return the received prefix. If the required safe state is ultimately established, report the first failure as `BUS_TIMEOUT` or `BUS_ERROR`, as applicable; otherwise return `INTERNAL` |
| SP-016 | Four-wire SPI read-only exchange transmits fill | Do not increment `write_count`; retain only reliable received bytes. Three-wire reads release the shared line instead (SP-048) |
| SP-017 | SPI request has both counts zero | Return `INVALID` before select assertion |
| SP-018 | An otherwise valid half-duplex SPI request fits `max_message_size`. Both counts are nonzero and within their individual limits, but their sum exceeds `max_exchange` | Return `LIMIT` with zero counts and no select assertion. For oversized messages, see LC-038 |
| SP-019 | SPI mode 0, 1, 2 or 3 | Use the specified idle level, with eight complete cycles per byte. MOSI is presented and sampled on these edges: mode 0 falling, rising; mode 1 rising, falling; mode 2 rising, falling; mode 3 falling, rising. In modes 0 and 2, the first bit is valid before the first edge |
| SP-020 | SPI select setup, hold and inter-byte gaps vary by board while the advertised timing requirements are met | The host does not require continuous clocks. Board-specific timing remains subject to the cutoff and response-preparation deadline |
| SP-021 | SPI target polarity bit does not match the selected line's bit in committed `cs_polarity_mask` | Return `UNSUPPORTED` before select assertion, including when automatic select is disabled |
| SP-022 | SPI exchange times out; the clock has stopped and all selects are inactive, but the exchange may still resume | Return `INTERNAL` and inhibit the channel, not `BUS_TIMEOUT` |
| SP-023 | A full-duplex request asks to write and read four bytes. A `BUS_TIMEOUT` response returns three reliable read bytes but reports only two bytes written | Reject as a transport failure: clocking the three read bytes also clocked three requested write bytes |
| SP-028 | Current `clock_hz` is above `min_hz`; request a ceiling equal to `min_hz`, then separately one below it | Select and return `min_hz` for the first request, lowering the committed rate without crossing the floor. Return `INVALID` for the lower ceiling |
| SP-029 | With `min_hz = 1000` and `operation_ms = 100`, set a 1000 Hz ceiling. Verify `OK` at 1000 Hz and fresh same-session INFO with state 0 and `clock_hz = 1000`. Run a supported one-byte exchange with a cutoff 4 ms after END and no contention, target delay, fault or suspend | Reject the adapter's timing configuration as nonconformant: at 1000 Hz, clocking one byte alone requires 8 ms before cleanup and response preparation |
| SP-030 | Abort mid-cycle with CPOL 0, SCK high and select active | Stop clocking and release select before SCK falls to idle. No further edge occurs while selected |
| SP-031 | Abort mid-cycle with CPOL 1, SCK low and select active | Stop clocking and release select before SCK rises to idle. No further edge occurs while selected |
| SP-032 | A successful four-wire SPI read-only exchange clocks four `fill` bytes | `counter_tx_bytes` does not change; `counter_rx_bytes` increases by four |
| SP-033 | A successful full-duplex SPI exchange writes four bytes and requests two receive bytes | `counter_tx_bytes` increases by four. `counter_rx_bytes` increases by two, excluding the two received samples the exchange throws away |
| SP-034 | Run independent host cases with ceilings of 4 MHz and 6 MHz. In each case, pre-command INFO shows `min_hz` 1 MHz, `clock_hz` 4 MHz and `max_hz` 8 MHz. Inject an otherwise valid `OK` response reporting 2 MHz without a session change | Treat each response as a transport failure. The known 4 MHz rate fits both ceilings; the 4 MHz request must preserve it |
| SP-035 | `SET_CONFIG` has a wrong length, including 11 bytes, reserved `settings` bits, a nonzero count or a nonzero target. Separately, a response has a wrong length, count, correlation or payload | Device: `MALFORMED`, even if a feature is absent. Host: treat an invalid response as a transport failure. Requests and `OK` are 15 bytes; errors are 10 |
| SP-036 | `SET_CONFIG` has a polarity bit at or above `cs_count`, or word delay `0xff`, with the feature present and absent | Return `INVALID` in both cases. A `MALFORMED` problem takes precedence |
| SP-037 | `SET_CONFIG` changes board-fixed polarity without bit 0, sets an unsupported `settings` bit, or requests a positive unsupported delay. Vary each feature alone | Return `UNSUPPORTED`, not `UNKNOWN_COMMAND`, even if the timing budget is also exceeded |
| SP-038 | `SET_CONFIG` runs with each feature independently present or absent, including none, and with board-fixed active-high polarity. Send the fixed polarity and zero for unsupported fields | Succeed if otherwise valid; supported fields change independently. Unsupported word delay is zero in the response and `0xff` in INFO |
| SP-039 | `SET_CONFIG` changes all fields together, including nonzero to zero. Separately make any one field malformed, invalid, unsupported or over budget | Success replaces every field, and zero is an explicit value. A rejection changes none. INFO shows the old or new configuration, never a mixture; pins need not change simultaneously |
| SP-040 | `SET_CONFIG` runs in state 3 before a clock command; separately on a synchronized inhibited channel | State 3 and the committed clock are kept. After verifying INFO, inject an exchange before setting the clock in a device test: expect `CLOCK_NOT_SET`. The inhibited channel returns `CONTROLLER_INHIBITED` unless an earlier check rejects the request |
| SP-041 | Overlap INFO reads with `SET_CONFIG` while the implementation updates its fields, including a test pause between internal field updates. Test `OK` in states 0 and 3 without intervening faults | Each snapshot shows all old or all new settings, never a partial configuration. Publish the new settings before the response; physical GPIO transitions need not be simultaneous. After `OK`, the host verifies session, unchanged state and clock, and all accepted settings in a fresh INFO before any further request on that channel. In state 3: `SET_CONFIG` → `OK` → INFO (3) → set clock → `OK` → INFO (0, selected rate) → exchange |
| SP-042 | A `SET_CONFIG` response is lost, malformed or mismatched, possibly after settings changed | Report unknown completion and read INFO; do not retry automatically. A later caller-requested operation validates current settings before any exchange |
| SP-043 | `SET_CONFIG` fails after execution begins | INFO keeps the previous settings. Return the first `BUS_TIMEOUT` or `BUS_ERROR` after safe cleanup, otherwise `INTERNAL`. Restore the previous settings before later bus work, and inhibit where required. The host verifies INFO before resuming |
| SP-044 | Reset an SPI channel with nondefault settings. Repeat with a shared-hardware fault during reset. Separately inject a changed setting in same-session INFO after reset `OK` | Successful reset restores the committed clock and settings, including after the fault. Other affected channels need their own resets. The host checks session, state, clock and every setting. If a retained SPI setting differs in the same session, leave the channel unused for the rest of that session; do not send corrective `SET_CONFIG`. See the separate recovery cases below |
| SP-045 | A new session follows nondefault SPI settings | Device Identity and INFO publish the same new session ID, and counters clear. Settings return to board polarity, automatic select enabled, three-wire disabled and zero delays, with `0xff` for unsupported word delay |
| SP-046 | Change polarity while no exchange is active, then exchange on each select with matching target polarity | Levels follow `(~asserted_mask XOR cs_polarity_mask) AND valid_cs_mask`. The change generates no clocks or intentional selection; record observable level changes |
| SP-047 | Disable automatic select, exchange, then enable it again. Separately use an invalid select or mismatched polarity while disabled | While disabled, every adapter-controlled select is driven inactive, not tristated; data and clock still run, and validation still applies. Normal behavior returns when enabled. No select is held across requests |
| SP-048 | Three-wire write-only, read-only and half-duplex write-read with nonzero `fill`, in each advertised mode and bit order on a known shared pin | Drive the line for writes; release it before the first read edge and ignore `fill`. Write-read uses one select interval with no extra clocks. Return the reliable read prefix |
| SP-049 | A three-wire exchange has both counts nonzero and full duplex selected; separately, its mode is also unsupported | Return `INVALID` before bus activity in both cases. Bit 12 is ignored when only one count is nonzero |
| SP-050 | A three-wire exchange completes, fails or aborts with controller or DMA work pending. Separately inject loss of release confirmation for an adapter select or the shared line | Check shared-line release before response preparation. On abort, stop clocks, release the select, then restore idle SCK without another edge while selected. If safety cannot be confirmed, verify cleanup attempts, `INTERNAL` and state 1; the host assumes neither stopped clocks nor released pins. External selects and target drive are outside the guarantee |
| SP-051 | Test zero and positive word delays with one byte, multiple bytes and a half-duplex write-to-read boundary. Also enable both delays together | Every inter-word gap, including that boundary, meets the minimum at CPOL. No word delay follows the last byte. On success the full configured post-transfer minimum still applies there (SP-052). No extra clocks; select stays asserted unless disabled |
| SP-052 | Post-transfer delay is zero or positive, with automatic select enabled and disabled; separately abort during the wait | The wait follows the last byte with SCK at CPOL, before select release and `OK` preparation, even with automatic select disabled. An abort skips the remaining wait and cleans up within the deadline |
| SP-053 | `SET_CONFIG` requests supported delays that fail the timing inequality, or pass it but cannot meet the cutoff with setup, scheduling and cleanup | Return `LIMIT`. Use non-wrapping arithmetic, `B=min(max_exchange,max_write+max_read)` and zero for unsupported word delay. Do not shorten delays or split exchanges |
| SP-054 | USB suspends during an unstarted or executing `SET_CONFIG`, during an exchange delay, or during a CS-polarity update across multiple GPIOs. For the polarity case, inject aborts between pin updates; on RP2040/RP2350 implementations under test, exercise suspend or abort at each update | Keep an unstarted request and its remaining time. Executing work neither pauses nor gains time. After an aborted polarity update, return `BUS_TIMEOUT` if safe state is established, retain old settings in INFO and leave state unchanged. State MAY be 1 instead if the old settings or pin routing can't be confirmed. In either state, do no bus work until the old settings and GPIO levels are restored. Return `INTERNAL` with state 1 if safe state cannot be established. On success, INFO reports the complete new setting; GPIO changes need not be simultaneous. Record transitions without imposing a glitch-free guarantee. Keep a prepared response until resume unless the session ends. This case does not claim support or test results for either board |
| SP-055 | A shared controller alternates between channels with different settings, including three-wire mode and delays where supported | Each exchange uses its own channel's clock, routing and settings, without activity on another bus. Switching or resetting one channel does not change another's settings |
| SP-056 | INFO has reserved configuration bits, unsupported active settings, polarity bits outside `cs_count`, an inconsistent word-delay sentinel or a nonzero unsupported post-transfer delay | Reject that channel's INFO before using it; other channels remain usable |
| SP-057 | `SET_CONFIG` requests post-transfer delays 0 and 65535 and supported word delays 0 and 254; separately `0xff` or an over-budget value | Boundary values succeed when the timing guarantee permits them, without rounding down. `0xff` is `INVALID`; an over-budget value is `LIMIT` |
| SP-058 | `SET_CONFIG` changes several fields and is rejected, succeeds, or fails after execution begins; read counters before execution and around response preparation | Rejection changes no control, transaction or byte counter. Execution adds one control at entry for the whole command, and no transactions or bytes. A prepared `0x13`–`0x15` fault counts once even if delivery fails |
| SP-059 | Unassigned commands `0x44`, `0x45` and `0x46` arrive; separately with the last answered sequence, or a wrong length within `max_message_size` | Return `UNKNOWN_COMMAND` before any length check, or `DUPLICATE` for the repeated sequence. No control, transaction or byte counter changes, and nothing is converted to `SET_CONFIG` |
| SP-060 | Otherwise valid SPI INFO has `operation_ms = 1`, `min_hz = 1000000`, `max_write = max_read = max_exchange = 2` and both delay features. With `word_delay_us = 10`, test `post_transfer_delay_us` 973, 974 and 975. Then clear the word-delay feature, set `word_delay_us = 0xff` and test 984 and 985 | Host accepts 973 and 974, and rejects 975 as invalid INFO, even though the clock-only check passes. Without word delay, treat `0xff` as zero: accept 984 and reject 985. A rejected INFO excludes only that channel. Acceptance does not prove that the adapter meets its cutoff |
| SP-061 | With automatic select disabled, abort before the exchange finishes, first between the leading and trailing edges of a cycle and separately between complete cycles. Test CPOL 0 and 1 with safe cleanup | Stop data clocks. Between edges, restore SCK to CPOL with exactly one edge. Between cycles, SCK is already at CPOL: no restoration edge. Adapter-controlled selects stay inactive throughout |
| SP-062 | With automatic select disabled, measure SCK before successful one-byte exchanges. Test both starting levels against each supported CPOL, including the first exchange without mode history, repeated and changed modes. Between exchanges issue a clock command and `SET_CONFIG` keeping automatic select disabled | Starting SCK equals requested CPOL: 16 data edges only. Otherwise: one alignment edge followed by 16 data edges. Neither intervening command generates an edge |
| SP-063 | A caller chose three-wire mode, automatic select off or delays; a new session starts and INFO shows the defaults | Before the first exchange, the host compares every setting, sends `SET_CONFIG` with the caller's settings and confirms them in INFO, or leaves the channel unused. Setting the clock alone is not enough |
| SP-064 | A new owner takes over a clean channel in the same session; INFO shows settings from the earlier owner that differ from what its caller expects | Before the first exchange, the host sends `SET_CONFIG` with its caller's settings and confirms them, or leaves the channel unused |
| SP-065 | Two peripherals on one channel need different settings, such as three-wire and four-wire mode, with a separate caller for each. Alternate exchanges between them, then repeat two exchanges to the same peripheral | The host sends and confirms `SET_CONFIG` before an exchange whenever the committed settings differ from what that caller expects. It need not resend it between two exchanges that need the same settings. Every `SET_CONFIG` keeps the same polarity mask. No other caller's request runs between a `SET_CONFIG` and the exchange that depends on it. If the settings cannot be confirmed, the exchange is not sent |
| SP-066 | Select 0 has an active-low peripheral and select 1 an active-high one. INFO starts with polarity mask `0x00`. Callers then use select 0, select 1 and select 0 again, and one caller asks for a conflicting mask | Before any exchange, the host sets mask `0x02` and confirms it; it never switches the mask between callers and refuses the conflicting request. Select levels, with select 1 as the high bit, are `01` when idle, `00` during a select 0 exchange and `11` during a select 1 exchange. Only the addressed peripheral is ever selected after the mask is set |
| SP-067 | A host requests a clean first edge with external selection. Test matching, opposite and unknown initial SCK, with and without hardware coordinating selection. Repeat after a CPOL change, abort, channel reset and session change | Without coordination, refuse before exchange Output unless SCK is known to remain at CPOL until data starts. With coordination, verify selection after any alignment and before data. After abort or reset, deselect and recheck; after session change also restore settings before selection |

**SP-015 sampling-edge variations.** Use a one-byte four-wire full-duplex
exchange with automatic select, known write progress and reliable samples.
For each supported CPHA, trigger a USB suspend abort just before and just
after the eighth sampling edge, with safe cleanup and no earlier failure.
Count edges from the first data edge. For CPHA 0, explicitly trigger the
post-sample abort after data edge 15 and before edge 16, while the byte's
sixteenth clock edge has not occurred. Expect `BUS_TIMEOUT` after resume.

| CPHA | Data edges before abort | `write_count`, `read_count` | Response data |
| --- | ---: | --- | --- |
| 0 | 14 | 0, 0 | None |
| 0 | 15 | 1, 1 | Sampled byte |
| 1 | 15 | 0, 0 | None |
| 1 | 16 | 1, 1 | Sampled byte |

For the 16-edge case, use a nonzero supported post-transfer delay to keep
the exchange executing after the final edge. In both 15-edge cases verify
select release before SCK returns to idle. That cleanup edge does not count
as a sample. For CPHA 0, capture SCK through edge 15 and the abort to prove
there was no edge 16 before cleanup. Check that the byte counters advance by
the reported counts.

**SP-061 external-select variation.** Use an authorized fixture with automatic
select disabled, CPHA 1, known write progress and a one-byte four-wire
full-duplex exchange. For each supported CPOL, start at idle and keep external
CS asserted through cleanup. Trigger a suspend abort after data edge 15,
before edge 16, with no earlier failure and safe cleanup. Trace external CS,
SCK and the response. Verify one trailing edge back to idle while externally
selected, then deselect before reuse. The fixture can sample bit eight on
that edge, but the response after resume is `BUS_TIMEOUT` with both counts
zero and no payload. Neither byte counter advances.

**SP-035 to SP-067 common conditions.** Unless a case says otherwise, use
validated SPI INFO, a ready channel, an active and synchronized session, and one
tracked request at a time. Requests fit `max_message_size`, are at least 10
bytes, use an assigned command and a nonzero sequence different from the last
answered one, and are valid except for the fault under test. `MALFORMED`,
`INVALID`, `UNSUPPORTED`, `LIMIT`, `CONTROLLER_INHIBITED` and the other
pre-execution statuses must occur before execution, with zero counts and no
payload, and change no setting or pin. A failed check does not authorize an
exchange or a speculative probe.

**SP-041 host variation.** Start in state 0 with three-wire support and
four-wire mode active. Return a valid `SET_CONFIG` `OK` echo enabling
three-wire mode, then supply well-formed INFO with the same session, state
and clock but four-wire mode still active. The host reports the discrepancy
and sends no exchange while the settings remain unconfirmed. The ban on
corrective configuration in SP-044 applies only after a successful reset.

**SP-044 recovery cases.** A changed session ID requires rediscovery.
With unchanged settings, a later fault can leave INFO in state 1 despite
reset `OK` (LC-083 and LC-084). Block bus work, but allow another reset
if the stream is synchronized and recovery is safe. State 3 still needs a
clock command before an exchange.

**SPI configuration observation.** Use a separate case for each field, feature,
boundary, mode, bit order and failure variation. Validate host handling against
a controlled fake, and device behavior against a fake model or instrumented
firmware, according to the profile. A model cannot establish physical pin
behavior. Electrical cases require known-safe wiring and explicit fixture
authorization for polarity changes and select disable; never apply them to
unknown peripherals. Use instrumentation for atomic commitment, shared-pin
release, queued DMA and first-failure ordering, and record `skip` or
`inconclusive` where those events cannot be established.

For SP-051, measure from each word's last clock edge to the next word's first
edge. For SP-052, observe the final byte, SCK idle, wait, select release where
enabled, and response preparation. A one-byte exchange has no inter-word wait.
Positive waits are minimums, not exact latency promises. For SP-053 and SP-057,
check immediately below, at and above the necessary timing bound where
representable; equality alone does not prove sufficient setup/cutoff margin.

### USB sessions and ownership

For stale requests in US-010, US-042 and US-047, assume no accepted System
Reset is in progress. RC-049 covers the interval before reboot detach.

| ID | Case | Expected behavior |
| --- | --- | --- |
| US-001 | USB suspend while a response is ready | Preserve the session and hold the response until resume, unless the session ends |
| US-003 | The adapter's cutoff occurs during I²C acquisition before START; cleanup is safe | Prepare `BUS_BUSY` within `operation_ms`; preserve it until resume or discard it if the session ends |
| US-004 | The adapter's cutoff occurs during SPI select setup or exchange; cleanup is safe | Prepare `BUS_TIMEOUT` within `operation_ms`; preserve it until resume or discard it if the session ends |
| US-005 | Safety cannot be established after an operation is stopped at the cutoff | Publish state 1 and prepare `INTERNAL` within `operation_ms` |
| US-006 | Accepted `SET_INTERFACE` selects the already-active alternate setting | End the USB session exactly as for a setting change |
| US-007 | Accepted device-level `SET_CONFIGURATION` selects the current configuration containing the OHBP interface | End the USB session exactly as for a configuration change |
| US-009 | USB reset with an old controller completion pending | Invalidate old work; the late completion must not affect the new session |
| US-010 | USB reset with a request running and another still queued in the host | The adapter abandons the running request and never answers it. If the queued request arrives after configuration, the adapter handles it as a new-session request. The host uses the channel only once such writes can no longer arrive |
| US-011 | USB session end clears counters | Clear every counter, sequence history and partial frame; do not carry prepared work across the session |
| US-012 | Repeated suspend occurs during an operation | Apply the same rule to each suspend; active work never pauses and never gains time from resume |
| US-013 | Suspend occurs while waiting for a shared resource before execution | Preserve the request and remaining deadline; do not return `RESOURCE_BUSY` merely because suspend entered |
| US-014 | The adapter aborts executing work because of suspend: an I²C request waiting for a free bus, an I²C transfer after START, or SPI select setup or exchange | If cleanup is safe, prepare `BUS_BUSY` with zero counts for the first and `BUS_TIMEOUT` for the others; otherwise `INTERNAL` |
| US-026 | A powered adapter starts a new session for any reason. Test at least one USB reset followed by `SET_CONFIGURATION`, a repeated `SET_CONFIGURATION`, an accepted `SET_INTERFACE`, and an MCU software or watchdog restart while adapter power remains present | Device Identity and every channel INFO report the same nonzero `session_id`, different from the preceding session, with startup channel state. The host stops all channels and repeats discovery |
| US-027 | During discovery a valid INFO differs from Identity, either as the only channel or alongside a matching channel | Restart discovery before any write. Ignore IDs from invalid INFO (DI-003) |
| US-034 | `CLOCK_NOT_SET` after the host set the clock in its expected session | That request did not run; treat a session change as possible, stop all channels and repeat discovery |
| US-042 | A pre-reset transfer or exchange arrives in state 3 with a nonzero, nonduplicate sequence and passes all earlier checks in the new session. Separately, an otherwise valid stale SPI exchange expects the previous polarity, which differs from the restored board default for that select | Return `CLOCK_NOT_SET` for the first case. Return `UNSUPPORTED` for the polarity mismatch before checking the clock. Both responses have zero counts and no data; no bus activity or state change |
| US-043 | Two session changes occur between INFO reads and `session_id` is unchanged | The equal value does not prove that the session is the same |
| US-046 | Session changes while old Input is buffered and a write is still queued | Stop outstanding operations and rediscover. Do not claim that rediscovery alone excludes the old write or response |
| US-047 | A pre-reset clock command arrives in state 3 with a nonzero, nonduplicate sequence. Use a valid, supported rate in the new session, an available controller and no fault or suspend. Separately use an otherwise valid exact I²C rate in 1 to 1,000,000 Hz supported before reset but unsupported now | First: return `OK` with the selected rate and publish state 0. Second: return `UNSUPPORTED` with zero counts and no data; retain state 3 and the new session's startup clock |
| US-048 | Initial `SET_CONFIGURATION` configures the interface, or one USB reset is followed by initial configuration | Start exactly one session for that configuration; do not end it because of the same request |
| US-049 | A session change is detected while requests on other channels are unresolved and old Input is buffered | Stop all channels, report unresolved requests as completion unknown and repeat discovery. Do not claim discovery alone excludes old traffic |
| US-050 | INFO shows unexpected state 3 after a clock was set in the host's expected session | Treat a session change as possible, stop all channels and repeat discovery |
| US-051 | A new owner reopens the interface after a crash; the earlier request or response may still arrive, and INFO has the same `session_id` | Do not claim matching INFO excludes earlier traffic. The user decides whether to request an operation |
| US-052 | A host has exclusive ownership, establishes a new session, but cannot exclude an earlier queued write or buffered response | Do not claim a new session alone excludes host-buffered traffic. The user decides whether to request an operation |
| US-053 | A new owner has exclusive ownership, has excluded stale traffic and knows the last `seq` on a synchronized channel or knows it was unused this session. Include the inhibited-channel and SPI reset variations below | After discovery, complete pending INFO checks and honor session restrictions before sending any channel request. If eligible, the first request, including any recovery command, uses a nonzero `seq` different from the preceding request's if there was one |
| US-054 | An executing operation continues during suspend | Count its execution, including any wait for a free I²C bus, and its cleanup and response preparation time toward `operation_ms`; preserve any prepared response until resume |
| US-055 | USB suspends with 5 ms remaining, after a complete request is accepted but before execution. Test before and during validation | Preserve the request, channel busy state and 5 ms deadline. Resume validation or processing after USB resumes; discard only if the normal validation rules require it. Do not report `BUS_TIMEOUT` solely from suspend. US-054 covers time that does count |
| US-056 | Suspend occurs after a partial Output message has been accepted and the session remains active | Preserve the assembly state, channel boundary and remaining reports until resume |
| US-057 | Output has arrived but is unprocessed, and a response is partly sent, when the session ends | Send no old response and publish no old state, clock or counters in the new session; the first request in the new session gets only its own response |
| US-058 | Suspend causes an executing clock or channel reset command to be aborted. No other failure occurred first. Test each command, then resume USB | Prepare `BUS_TIMEOUT` with zero counts if cleanup is safe, otherwise `INTERNAL`. `INTERNAL` leaves state 1. With `BUS_TIMEOUT`, a reset leaves state 1; a clock command keeps the previous committed clock and state, or MAY use state 1 if that clock, the SPI settings or the routing can't be confirmed. Preserve the prepared response until resume unless the session ends; do not execute the command again on resume |
| US-059 | During suspend, the adapter loses session, channel state or an unsent response that it must preserve | Detach and reattach instead of resuming the old session. The new session has cleared counters and sends no old response; if the adapter stayed powered, `session_id` differs |
| US-060 | A user requests another operation after an earlier request or response may still arrive | Document that old work may execute and old responses may be mistaken for the new result, including apparent success. Validate discovery and requests; report detected failures without automatic replay. Do not claim that matching IDs or sequence selection establish synchronization |
| US-061 | When the earlier sequence is unknown, the first `seq` matches the adapter's last answered request | Report `DUPLICATE`; do not automatically resend the request. Its earlier operation's outcome remains unknown |

**US-053 inhibited-channel handover.** Give the new owner identical state-1
INFO in two runs. Before inhibition, the previous owner successfully set the
startup rate in one run and successfully reset an unclocked channel in the
other. Both add one control. With trusted history, a safe, successful reset
and no later fault, verify state 0 in the first run and 3 in the second.
Withhold the history in a third run: in verified mode the host leaves the channel
unused or starts a new session and excludes old traffic, without a trial channel
reset. A user-requested operation with unknown history follows US-060.

**US-053 SPI reset handover.** Use a clocked SPI channel with nondefault
settings. Give the new owner same-session, state-0 INFO with the expected
clock. Test separately:

- The previous owner already detected changed settings after reset `OK`.
  Even if INFO now matches the pre-reset settings, send no channel request
  for the rest of this session, including corrective `SET_CONFIG`.
- Ownership changes after reset `OK` but before the INFO check. With trusted
  pre-reset settings, verify fresh INFO against them before any channel
  request. Allow normal use on a match; a mismatch bars use for the rest of
  the session. Without the pre-reset snapshot or reliable eligibility history,
  leave the channel unused or start a new session and exclude old traffic.

### Clock and recovery

| ID | Case | Expected behavior |
| --- | --- | --- |
| RC-001 | Reset enters execution, establishes the safe state and verifies the committed clock and SPI settings where applicable | Increment `counter_controls` once at execution entry; publish state 0, or state 3 if no clock command has succeeded in this session, then return `OK`. Success adds no second control increment; other counters remain unchanged absent their defined events |
| RC-002 | Successful reset completes and INFO has a changed `session_id` | Do not rely on the reset result for the new session; stop all channels, mark unresolved work unknown and restart discovery |
| RC-004 | Reset execution cannot restore or verify the clock, but the adapter establishes the protocol's required safe state | Publish state 1 and return `BUS_ERROR` with zero counts. If safe state cannot be established, return `INTERNAL` instead |
| RC-005 | Clock or reset enters execution and prepares a response with status `0x13`, `0x14` or `0x15` | Increment `counter_controls` when execution begins and `counter_faults` when the fault response is prepared, whether or not USB delivers that response |
| RC-006 | Host has an I²C or SPI operation with unknown completion | Do not replay automatically. Attempt a status read after a transport failure and let the user decide whether to request another operation or reset |
| RC-007 | Reset enters execution when `counter_controls` is `0xffff`, with no other control execution | The control counter wraps to zero at execution entry and remains zero on completion, whether reset succeeds or fails |
| RC-008 | Inhibited channel receives a reset that cannot be attempted safely | Return `CONTROLLER_INHIBITED` without executing the reset; the channel remains inhibited |
| RC-009 | Reset fails after execution begins and prepares a fault response in the same session | Publish state 1 before the error response; increment `counter_controls` once at execution entry and `counter_faults` once at response preparation. Do not add another control increment at completion |
| RC-010 | Reset reaches its execution cutoff while INFO reports state 2 | Publish state 1 before making the response available; return `BUS_TIMEOUT` if cleanup is safe, otherwise `INTERNAL` |
| RC-011 | The host response deadline expires without a valid response to an outstanding request | Report completion unknown and attempt a status read without replay or automatic reset. Before a later caller-requested operation, validate fresh INFO. An earlier backend read timeout (LC-066) alone does not trigger this recovery |
| RC-012 | System Reset report `0x02` receives action `0x01` | Accept when the status stage completes, then detach, restart and reattach in a new session |
| RC-013 | Status stage does not complete, for example because a new SETUP packet arrives | Discard the pending reboot; handle any independent session end normally |
| RC-014 | System Reset report `0x02` receives action `0x00` or another reserved action | Stall the write; no reboot, state change or session end |
| RC-015 | System Reset report `0x02` receives wrong length or nonzero reserved bytes | Stall the write and start no reboot |
| RC-016 | Adapter reattaches after a reboot | Start the new session with status `Ready` |
| RC-017 | System Reset status has a reserved value or nonzero reserved bytes | Reject the status report; infer nothing about the reboot |
| RC-020 | System reboot write completes | Treat it as acceptance only; keep unresolved operations unknown and wait for the intended adapter to return after restart. A changed session ID alone is insufficient (RC-049) |
| RC-023 | Interface-wide transport failure (endpoint halt or unidentifiable bad Input report) while other channels are active | Report all outstanding operations as unknown, attempt status reads and issue no automatic replay or reset. A later caller-requested operation checks its channel's INFO |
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
| RC-047 | A channel reset succeeds while INFO still reports state 2, and no independent unsafe condition arises | Publish state 0 if the clock was set in this session, otherwise state 3, before making the `OK` response available |
| RC-049 | Status stage completes and the adapter accepts reboot. Include the reconfiguration variations below | Change report `0x02` status to `Rebooting` between acceptance and detach; all successful reads during that interval return that status |
| RC-051 | An adapter returns after reboot but its identity as the intended adapter cannot be established | Do not use it |
| RC-052 | Discovery keeps seeing inconsistent sessions, or the adapter does not return after reboot | Stop after the finite discovery time limit or reboot wait, respectively |
| RC-053 | System Reset occurs while the USB host and path remain operational | The host USB stack registers removal of the pre-reboot device before enumerating the returning device; an application notification is not required |
| RC-054 | A complete short-header or zero-`seq` request reaches the processing deadline | Discard it, send no response and count it once in `counter_discards`; a later valid request is processed normally |
| RC-056 | An exclusively owning host is authorized to reboot after a channel response is lost, or after a previous owner crashed with channel traffic uncertain. No earlier System Reset write can still arrive or has uncertain acceptance in this session | Stop channel Output and permit System Reset without using the affected stream; keep unresolved requests completion unknown and exclude old traffic before using the new session |
| RC-057 | An earlier System Reset write may still arrive, or its acceptance or completion is uncertain in the current session | Do not repeat it or issue another System Reset write; wait for a new session or use another recovery method |
| RC-059 | The host's own policy does not permit a recovery reboot | Do not issue System Reset; OHBP itself provides no host authorization |
| RC-060 | A reboot write has uncertain acceptance and an independent USB reset starts a new session | Do not replay the write automatically. A new reboot requires rediscovery, exclusive ownership, policy authorization, stopped channel Output and confirmation that no earlier reboot write can arrive |
| RC-061 | A valid System Reset data stage completes, but its USB status stage has not completed | The reboot is not accepted yet. Bus work and the session continue, and the adapter does not detach |
| RC-062 | Accepted System Reset status stage completes while a stuck bus prevents cleanup from finishing | Detach, restart and reattach without waiting for the bus |
| RC-063 | A channel reset passes validation and begins execution; no independent unsafe condition arises during recovery | Publish state 2 before attempting recovery; keep it until the final state is ready |
| RC-064 | A channel reset is rejected before execution | Leave the previous INFO state unchanged; never publish state 2 |
| RC-065 | A clock or channel reset prepares a `BUS_TIMEOUT`, `BUS_ERROR` or `INTERNAL` response with no other faults in the session. Controlled INFO reads finish before, overlap, and start after preparation, all before delivery | The first read excludes the fault. The overlapping read returns a consistent before or after snapshot. The last read includes exactly one `counter_faults` increment |

**RC-049 reconfiguration variations.** Between confirmed acceptance and
detach, separately inject an accepted `SET_INTERFACE` for the OHBP interface,
an accepted `SET_CONFIGURATION` retaining it, and a USB reset followed by
configuration. Record acceptance, session changes, detach, restart and
reattachment in order.

- Device: verify the intervening session ID changes. While configured, read
  `Rebooting`, check that a further reboot write stalls and inject a valid
  clock request. Expect no execution, no Input and no restart of the teardown
  deadline. Read INFO before and after the dropped clock request, and repeat
  with a malformed Output report: `counter_discards` does not change. Verify one
  reboot and `Ready` after restart and reattachment.
- Host: present a changed session ID with `Rebooting` before detach. Expect
  no channel Output, repeated reboot or success claim. Test both confirmed
  return of the intended adapter, shown by a valid `Ready`, and expiry of the original wait deadline
  without confirmation. On expiry, the host stops and reports uncertainty.

**RC-049 applicability.** Do not delay detach to create a test window.
For each physical variation, documented evidence that the implementation
cannot accept that reconfiguration before detach (for example, immediate
detach on acceptance) permits `not_applicable` for that variation only.
Record the evidence. If the rig misses the window, record `skip`; if the
event order cannot be established, record `inconclusive`. Neither exempts
the independent host-side test against a controlled peer, which remains required.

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
