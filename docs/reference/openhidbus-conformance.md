# OHBP v1 conformance plan

This document lists scenarios for testing the [v1 protocol](openhidbus-protocol.md)
and says how to turn them into executable tests. It is not normative. If a
scenario and the protocol differ, the protocol governs and the scenario needs
fixing.

Scenarios cover behavior that the protocol defines, plus the backend handling a
host needs to exchange reports correctly. Advice about locks, buffers and other
internal design belongs in the [host](openhidbus-host.md) and
[device](openhidbus-device.md) guides.

## Contents

- [What a result shows](#what-a-result-shows)
- [Writing a test case](#writing-a-test-case)
- [Recording a run](#recording-a-run)
- [Requirement coverage](#requirement-coverage)
- [Report and message examples](#report-and-message-examples)
- [Scenarios](#scenarios)

## What a result shows

Each profile supports a different claim:

| Profile | What runs | What a full pass shows |
| --- | --- | --- |
| `wire` | Exact bytes and state changes, using a fake peer | The implementation matches the tested v1 vectors. Says nothing about an OS or a physical bus |
| `host` | Host cases on a named operating system and backend | That host passed the tested cases on that backend |
| `device` | Device cases on named firmware and a named controller, with bus traces | That firmware passed the tested cases on that controller |
| `integrated` | Host and device together, with USB and bus traces | That exact combination passed the tested end-to-end cases |

Claim conformance for a profile only when an approved test suite covers it and
every case required for that profile has passed. For anything less, list the cases
that ran. A claim about USB reset recovery names the operating system and
backend. A claim about removal during System Reset also names the host
controller and hubs, and says how removal was observed.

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

For an unbounded eventual-delivery requirement, record the observation window,
conditions and observed delivery time. Delivery within the window is evidence,
not proof for every execution. If delivery has not occurred when the window
ends, record an inconclusive result rather than a protocol failure based solely
on that window. A separate, justified implementation-specific bound can be
tested and reported as such.

**Applicability.** Start with the cases marked `required` for the profile.
For a single-channel case, check all conditions in `capabilities` on the
same channel. If any channel qualifies, run the case on a qualifying channel.
If none qualifies, record `not_applicable` with the relevant validated INFO
values for each candidate. Missing or invalid INFO cannot justify an exemption.
When a fake adapter supplies INFO, configure it with the values the case
requires.

A case is also not applicable if a fixed characteristic of the board or
firmware rules it out, even though INFO does not show it. Examples are a board
with no shared hardware, or firmware that always knows its write progress.
Record the characteristic and the evidence for it. A condition that only failed
to arise during a run does not qualify; record `skip`.

Keep test equipment limits separate. If the harness cannot apply a required
stimulus, record `skip`. If the case runs but the observations cannot establish
the result, record `inconclusive`. Both block the profile claim.

**Recording bytes.** Record a well-formed report as all 64 bytes, starting with
the report ID. Record a malformed report exactly as delivered, with its actual
length; do not pad or shorten it. If the backend supplies the report ID
separately, record the ID and the data separately. For a control transfer,
also record the setup packet.

**Assignments by family.** Check each case against these:

| Family | Side | Profiles |
| --- | --- | --- |
| `TR`, `LC` | Set for each case | `wire`, plus `host` or `device` to match the side |
| `DI` | Host, except `DI-001` and `DI-010`, which test the device | `wire`, plus `host` or `device` to match the side |
| `I2`, `SP` | Device, except cases where the host checks INFO or a response | `wire`, plus `device` or `host` to match the side |
| `US`, `RC` | Set for each case | `host` or `device` to match the side, plus `integrated` for USB reset, removal and reboot |

A test suite is ready for approval when every case has all of these fields, every
requirement is covered or has a reviewed reason why it cannot be tested, and
someone other than the author has checked the expected bytes. It reports the
number of cases that are complete for each profile.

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

A failed, skipped or inconclusive required case blocks the profile claim. Keep
the record of every attempt. A rerun refers to the earlier attempt and says why
it was repeated.

## Requirement coverage

This table shows where each part of the protocol is tested. A scenario can
appear in more than one row.

| Protocol section | Scenarios |
| --- | --- |
| [Interface and endpoints](openhidbus-protocol.md#interface-and-endpoints) | TR-012, TR-013, TR-016 to TR-018, TR-038 |
| [Report IDs](openhidbus-protocol.md#report-ids), [report descriptor](openhidbus-protocol.md#report-descriptor) and [Feature reports](openhidbus-protocol.md#feature-reports) | TR-007, TR-015, TR-016, TR-018 to TR-020, TR-040, TR-041, TR-045, TR-046, TR-050, DI-001, DI-005, DI-014 to DI-016 |
| [Frames](openhidbus-protocol.md#frames) | TR-001 to TR-011, TR-022, TR-023, TR-049, TR-051, TR-053 to TR-059, LC-017 |
| [Messages](openhidbus-protocol.md#messages) | LC-014, LC-015, LC-038, LC-043, LC-045 |
| [Requests and responses](openhidbus-protocol.md#requests-and-responses) | LC-001 to LC-003, LC-016, LC-061, LC-062, LC-087, LC-089 |
| [Checking a request](openhidbus-protocol.md#checking-a-request) | LC-004 to LC-007, LC-025, LC-038, LC-039, LC-091 to LC-094, LC-096, RC-038, RC-044, RC-054 |
| [Status values](openhidbus-protocol.md#status-values) and [valid responses](openhidbus-protocol.md#valid-responses) | LC-009, LC-019 to LC-023, LC-055 to LC-058, LC-064, LC-065, LC-090, RC-045 |
| [Sequence numbers](openhidbus-protocol.md#sequence-numbers) | LC-005, LC-007, LC-008, LC-029, LC-048, LC-053, LC-054, LC-076, LC-087, LC-088, US-053 |
| [Time limits](openhidbus-protocol.md#time-limits) | TR-036, LC-011 to LC-013, LC-049, LC-060, LC-063, LC-066, LC-077 |
| [Transport failures](openhidbus-protocol.md#transport-failures) | TR-006 to TR-011, TR-014, TR-017, TR-024 to TR-026, TR-032, TR-035 to TR-037, TR-043, TR-047, TR-048, TR-052, TR-059, LC-010, LC-067, LC-068, LC-098, RC-006, RC-011, RC-023 |
| [USB sessions](openhidbus-protocol.md#usb-sessions) | US-006, US-007, US-009 to US-011, US-026 to US-028, US-034, US-037, US-042 to US-044, US-046 to US-053, US-057, LC-037, RC-002, RC-056 to RC-060 |
| [Channel states](openhidbus-protocol.md#channel-states) | LC-024, LC-031, LC-040 to LC-042, LC-050 to LC-052, LC-083 to LC-086, LC-100, RC-035, RC-036, RC-038, RC-039, RC-044 |
| [Shared hardware](openhidbus-protocol.md#shared-hardware) | LC-018, LC-025, LC-030, LC-032 to LC-035, LC-044, LC-059, LC-083 to LC-086, LC-100 |
| [Suspend and resume](openhidbus-protocol.md#suspend-and-resume) | US-001 to US-005, US-012 to US-018, US-054 to US-056, US-058 |
| [Channel reset](openhidbus-protocol.md#channel-reset) | LC-003, LC-083 to LC-086, LC-100, RC-001, RC-002, RC-004, RC-005, RC-007 to RC-010, RC-024, RC-026, RC-033, RC-034, RC-043, RC-047, RC-055, RC-063, RC-064 |
| [Device Identity](openhidbus-protocol.md#device-identity-report-0x01) and [discovery](openhidbus-protocol.md#discovery) | DI-003 to DI-007, DI-009, DI-012, DI-014 to DI-016, US-027, RC-029, RC-052 |
| [System Reset](openhidbus-protocol.md#system-reset-report-0x02) | RC-012 to RC-017, RC-020, RC-026, RC-028, RC-032, RC-049 to RC-053, RC-056 to RC-062 |
| [Channel INFO](openhidbus-protocol.md#channel-info) | DI-002, DI-003, DI-010, DI-016, LC-069, LC-071, LC-073, LC-082, RC-042, SP-001, SP-002 |
| [Diagnostic counters](openhidbus-protocol.md#diagnostic-counters) | TR-023, TR-049, TR-054 to TR-058, LC-026, LC-027, LC-033, LC-059, LC-073, LC-080 to LC-082, LC-095, LC-097, LC-098, TR-011, TR-059, TR-053, LC-004, RC-054, US-011, I2-002, I2-030, I2-031, I2-040, SP-032, SP-033, RC-001, RC-005, RC-007, RC-009, RC-065 |
| [I²C](openhidbus-protocol.md#i²c) | All `I2` scenarios |
| [SPI](openhidbus-protocol.md#spi) | All `SP` scenarios |
| [Security](openhidbus-protocol.md#security) | Malformed input: TR-006 to TR-011, TR-016, DI-002, DI-003, DI-014, DI-016; counter privacy: LC-080, LC-081 |

## Report and message examples

These examples illustrate encodings. They are not executable vectors.

### Device Identity

This 64-byte [Device Identity report](openhidbus-protocol.md#device-identity-report-0x01)
advertises two I²C channels and one SPI channel. The example uses signature
`OHB1`, MCU name `DEMO`, board name `BOARD`, protocol version 1 and firmware
version 1.2.3. Zeros pad both names and fill the reserved bytes.

```text
01 4f 48 42 31 44 45 4d 4f 00 00 00 00 42 4f 41
52 44 00 00 00 01 01 02 03 02 01 00 00 00 00 00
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

Complete INFO vectors below contain report ID, all 63 data bytes and zero
counters/reserved fields. The I²C vectors show two channels in state 3 at
100000 Hz, with `session_id = 1`, or a mismatched `session_id = 2`. The SPI
vector shows the same session in state 3 at a 1 MHz clock, with one active-low
select:

- I²C 0, `session_id = 1`:
  `20 07 03 01 00 01 00 01 fe 03 a0 86 01 00 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- I²C 1, `session_id = 1`:
  `22 07 03 01 00 01 00 01 fe 03 a0 86 01 00 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- I²C 0, mismatched `session_id = 2`:
  `20 07 03 01 00 01 00 01 fe 03 a0 86 01 00 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 02 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- SPI 0, `session_id = 1`:
  `40 f1 03 01 00 80 00 80 00 80 00 fe 03 40 42 0f 00 40 42 0f 00 00 2d 31 01 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00`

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
| LC-043 | I²C transfer or SPI exchange returns `OK` with a short count, even though the message length matches its returned `read_count` | Reject the response as a transport failure, not a successful partial operation |
| LC-044 | Ready channel's shared-controller setup times out; cleanup is safe and shared hardware remains safe, but the committed clock or routing cannot be verified | Return `BUS_TIMEOUT` with zero counts and state 0 or 1. If state 1, the next otherwise valid transfer gets `CONTROLLER_INHIBITED`; if state 0, later bus work still uses the committed clock and correct routing |
| LC-045 | A clock response has the correct length for `OK`, `BUS_TIMEOUT`, or `BUS_ERROR`, but one count is nonzero | Reject it as a transport failure |
| LC-048 | An adapter answers three otherwise valid requests with sequences 10, 11, 10 in one session | The third request is not a duplicate of the first: only 11 is remembered |
| LC-049 | A response-bearing request is interrupted by session end, accepted System Reset or an adapter-side transport failure that prevents its response before `operation_ms` | The old response need not be prepared or delivered |
| LC-050 | A clock or reset returns `OK`, but INFO cannot confirm the expected session, ready state and committed clock | Do not start a transfer or exchange on that channel until it is recovered and confirmed. For example, `OK` for a reset does not override a following INFO read that reports state 1 |
| LC-051 | A clock or reset returns `OK`, and INFO confirms the expected session, ready state and committed clock | A transfer or exchange may proceed on that channel |
| LC-052 | A clock or reset returns `OK` and the host wants to send another request on that channel | Read INFO and check the expected session, state and clock first |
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
| LC-073 | INFO read overlaps a wrapping counter commit from `0xffffffff` to zero, except for the saturating reset counter | Return either the complete pre-wrap or complete post-wrap snapshot; never a mixed generation |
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
| LC-091 | An I²C transfer is not `10 + write_count` bytes long, or an SPI exchange is not `11 + write_count` bytes long. Test shorter and longer messages | Return `MALFORMED` with zero counts and no bus activity |
| LC-092 | A clock request is not 14 bytes long, or a reset request is longer than 10 bytes | Return `MALFORMED` with zero counts and no bus activity |
| LC-093 | An I²C transfer has any of target bits 10 to 14 set, or an SPI exchange has any of bits 13 to 15 set | Return `MALFORMED` with zero counts and no bus activity |
| LC-094 | A 10-byte reset request has a nonzero `write_count` or `read_count` | Return `MALFORMED` with zero counts and no bus activity |
| LC-095 | An I²C or SPI fault response reports `write_count = 0xffff`, including when some earlier bytes are known to have been written | `counter_tx_bytes` is the same as before the request |
| LC-096 | A valid read-only request with a nonzero `read_count`: 10 bytes for I²C, or 11 bytes for SPI including `fill`. No contention or faults | Accept it and return `OK` with the requested data; a `read_count` larger than the request data is not a length error |
| LC-097 | A transfer or exchange fails after receiving some bytes reliably, and a later byte is clocked but not reliably received. Safe cleanup succeeds | `counter_rx_bytes` increases by exactly the returned `read_count` |
| LC-098 | An adapter-side transport failure occurs after a transfer or exchange has moved some data bytes. The session continues and the adapter prepares no response | INFO reports state 1. `counter_tx_bytes`, `counter_rx_bytes` and `counter_faults` do not change |
| LC-100 | Shared hardware becomes unsafe during a reset, and the reset gives up before the cutoff | The reset fails with `BUS_ERROR` or `INTERNAL`; dependent channels stay inhibited. See the steps below |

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
5. Check that the reset is not counted as successful.

**LC-100 steps.**

1. While A's reset is executing, make the shared hardware unsafe.
2. Before the cutoff, with no suspend, make recovery impossible so that the reset
   gives up.
3. Check that every dependent channel publishes state 1.
4. Check that the response is `BUS_ERROR`, not `BUS_TIMEOUT`, if the adapter
   establishes the required safe state, otherwise `INTERNAL`.
5. Check that the reset is not counted as successful.

This case is not applicable to firmware that always keeps trying until the
cutoff; record the evidence.

### Discovery and INFO

| ID | Case | Expected behavior |
| --- | --- | --- |
| DI-001 | `SET_REPORT` to channel INFO | Stall the write without changing the channel or starting bus work |
| DI-002 | INFO `max_message_size` of 13, 14, 1022 or 1023 | Reject 13 and 1023; accept 14 and 1022 only if all other limits are valid |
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
| I2-035 | A request has nonzero write and read counts, but feature bit 1 is clear | Return `UNSUPPORTED` with zero counts and no bus activity |
| I2-036 | A request has zero write and read counts, but feature bit 2 is clear | Return `UNSUPPORTED` with zero counts and no bus activity |
| I2-037 | `write_count` exceeds `max_write`, or `read_count` exceeds `max_read`, while the complete message fits `max_message_size` | Return `LIMIT` with zero counts and no bus activity |
| I2-038 | I²C clock request asks for 0 Hz, or for a rate greater than 1,000,000 Hz, including a rate the adapter cannot produce | Return `INVALID`; preserve the previous `clock_hz` |
| I2-039 | I²C INFO advertises limits or a committed clock that fail the timing inequality | Reject INFO during host discovery; exclude that channel |
| I2-040 | A target NACKs a data byte during an active write. The adapter detects the data NACK but cannot determine how many data bytes were ACKed. Cleanup succeeds | Return `DATA_NACK` with `write_count = 0xffff` and `read_count = 0`; add no bytes to `counter_tx_bytes` |
| I2-041 | An I²C clock request asks for 100 kHz and receives an `OK` response reporting 200 kHz | Treat the response as a transport failure |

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
| SP-016 | SPI read-only exchange transmits fill | Do not increment `write_count`; retain only reliable received bytes |
| SP-017 | SPI request has both counts zero | Return `INVALID` before select assertion |
| SP-018 | An otherwise valid half-duplex SPI request fits `max_message_size`. Both counts are nonzero and within their individual limits, but their sum exceeds `max_exchange` | Return `LIMIT` with zero counts and no select assertion. For oversized messages, see LC-038 |
| SP-019 | SPI mode 0, 1, 2 or 3 | Use the specified idle level and sample edge; present MOSI on the opposite edge, except for the first CPHA-0 bit before the first edge; one byte has eight complete cycles |
| SP-020 | SPI select setup, hold and inter-byte gaps vary by board while the advertised timing requirements are met | The host does not require continuous clocks. Board-specific timing remains subject to the cutoff and response-preparation deadline |
| SP-021 | SPI polarity bit does not match `cs_high` | Return `UNSUPPORTED` before select assertion |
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
| SP-032 | A successful SPI read-only exchange clocks four `fill` bytes | `counter_tx_bytes` does not change; `counter_rx_bytes` increases by four |
| SP-033 | A successful full-duplex SPI exchange writes four bytes and requests two receive bytes | `counter_tx_bytes` increases by four. `counter_rx_bytes` increases by two, excluding the two received samples the exchange throws away |
| SP-034 | Run independent host cases with ceilings of 4 MHz and 6 MHz. In each case, pre-command INFO shows `min_hz` 1 MHz, `clock_hz` 4 MHz and `max_hz` 8 MHz. Inject an otherwise valid `OK` response reporting 2 MHz without a session change | Treat each response as a transport failure. The known 4 MHz rate fits both ceilings; the 4 MHz request must preserve it |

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
| RC-001 | `counter_resets < 0xffffffff` and reset establishes the safe state and verifies the clock | Publish the incremented `counter_resets` and state 0, or state 3 if no clock command has succeeded in this session; then return `OK` |
| RC-002 | Successful reset completes and INFO has a changed `session_id` | Do not rely on the reset result for the new session; stop all channels, mark unresolved work unknown and restart discovery |
| RC-004 | Reset execution cannot restore or verify the clock, but the adapter establishes the protocol's required safe state | Publish state 1 and return `BUS_ERROR` with zero counts. If safe state cannot be established, return `INTERNAL` instead |
| RC-005 | Clock or reset enters execution and prepares a response with status `0x13`, `0x14` or `0x15` | Increment `counter_controls` when execution begins and `counter_faults` when the fault response is prepared, whether or not USB delivers that response |
| RC-006 | Host has an I²C or SPI operation with unknown completion | Do not replay. After a transport failure, send nothing on the channel until a new session; after a valid `INTERNAL`, a channel reset can be sent |
| RC-007 | Reset after `counter_resets` reaches `0xffffffff` | A successful reset leaves the counter saturated |
| RC-008 | Inhibited channel receives a reset that cannot be attempted safely | Return `CONTROLLER_INHIBITED` without executing the reset; the channel remains inhibited |
| RC-009 | Reset fails after execution begins and prepares a fault response in the same session | Publish state 1 before the error response; increment `counter_controls` and `counter_faults`, not `counter_resets` |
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
| RC-026 | System reboot is accepted while a channel reset executes | Abort the reset, discard its response and do not count it as successful |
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
