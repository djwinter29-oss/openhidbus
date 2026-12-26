# Draft OHBP v1 conformance plan

This draft proposes scenarios for testing the [v1 protocol](openhidbus-protocol.md).
The protocol defines the requirements; the [host](openhidbus-host.md) and
[device](openhidbus-device.md) guides describe implementation choices.
Scenario IDs remain stable, so removed cases leave gaps.

The scenarios await review and approval before conversion to executable
vectors. The existing [test corpus](../../tests/conformance/README.md) does
not establish v1 conformance and is historical only. Its process guidance may
be reused, but none of its cases, values or expected results may serve as a v1
vector without independent review against this protocol. No v1 hardware
results are recorded here.

## Conformance evidence

An implementation MUST NOT claim OHBP conformance until an approved
executable suite covers:

- fixed report, frame and message layouts, using exact byte vectors;
- descriptor discovery, Device Identity and channel INFO validation;
- framing, reassembly and replacement rules;
- per-channel busy behavior and shared-hardware serialization;
- I²C address, ACK/NACK, arbitration and stretch cases;
- SPI modes, fill, duplex, select and partial receive cases; and
- channel reset, system reboot, USB session, `session_id`, suspend and
  stale-traffic cases.

Each kind of evidence supports a different claim, and a report must keep them
separate:

| Evidence | What it validates |
| --- | --- |
| Vector/fake | Exact bytes and state transitions for the named v1 cases; not OS delivery or peripheral behavior |
| Host/backend | HID report delivery and session handling for the named OS and backend; not physical bus behavior |
| Device/firmware | The tested firmware and recorded bus traces on the named controller or board; not every adapter design |
| Integrated hardware, opt-in | USB and bus traces for the named board, firmware, OS, host backend and wiring; no broader compatibility claim |

A claim about recovery after a USB reset MUST name the host backend and operating
system that were tested. A claim about observing removal during System Reset
MUST identify the operating system, host controller, any intervening hubs, and
how USB-stack removal was observed.

An approved conformance report MUST identify protocol version, repository revision,
implementation and firmware revisions, board and controller, operating system,
host backend, named cases, pass/fail counts and omitted combinations. Use
independently authored implementations or a separately reviewed fake when
assessing interoperability; tests generated solely from the implementation
under test do not provide independent evidence.

### Conformance profiles

An executable suite MUST assign every scenario an applicable profile. A result
supports only its declared profile:

| Profile | Required coverage | Permitted claim |
| --- | --- | --- |
| Wire-vector | All `TR`, `LC` and `DI` byte, framing, validation and state cases; applicable I²C/SPI codec cases | The named implementation matches the approved v1 vectors |
| Host/backend | Wire-vector cases plus host-owned `TR`, `LC`, `US` and `RC` cases on the named OS/backend | The named host/backend handles the tested v1 reports, sessions and recovery paths |
| Device/firmware | Wire-vector cases plus device-owned `TR`, `LC`, I²C, SPI, `US` and `RC` cases on the named firmware/controller | The named firmware/controller implements the tested v1 behavior |
| Integrated | Host/backend and device/firmware cases plus USB and bus traces for every named combination | The named end-to-end combination passes the listed cases |

Each case is `required` or `not applicable` for a profile. A result MUST NOT
silently omit a required case. A skipped required case, failed case or
unrecorded outcome blocks the profile claim. A narrower report MUST state the
exact completed subset and MUST NOT use “OHBP conformant” without a completed
profile.

The executable baseline MUST classify each case with one or more roles:
`host`, `device`, or `combined`. Use these defaults, then record explicit
exceptions in the case:

| Family | Default role | Default profiles |
| --- | --- | --- |
| `TR` | Mixed; each case states `host` or `device` | Host/backend or device/firmware; both for combined delivery cases |
| `LC` | Mixed | Host/backend and device/firmware for validation/correlation; one side where the assertion is side-specific |
| `DI` | Host, with a device fixture supplying the report | Host/backend and wire-vector |
| `I2`, `SP` | Device, with host response-validation counterparts where named | Device/firmware; integrated for bus traces |
| `US` | Combined | Host/backend, device/firmware or integrated according to the stated event |
| `RC` | Combined | Host/backend and device/firmware; integrated for reset and USB-path claims |

The baseline is complete only after every case has an explicit `roles`,
`profiles` and `required` assignment.

### Requirement traceability

This is the normative ownership map for the scenario inventory. Before the
suite is approved, every normative paragraph in the linked protocol section
must have at least one scenario or an explicitly reviewed `not applicable`
entry in the executable baseline.

| Protocol requirements | Primary scenarios |
| --- | --- |
| [USB binding, descriptor and Feature reports](openhidbus-protocol.md#usb-hid-binding) | `TR-015`–`TR-020`, `DI-001`–`DI-016` |
| [Frame encoding and invalid frames](openhidbus-protocol.md#frames) | `TR-001`–`TR-011`, `TR-022`–`TR-023` |
| [Message envelope and counts](openhidbus-protocol.md#messages) | `LC-004`–`LC-008`, `LC-014`, `LC-019`–`LC-023`, `LC-038`–`LC-045`, `LC-055`–`LC-058` |
| [Request lifecycle, status and timing](openhidbus-protocol.md#requests-and-responses) | `LC-*`, applicable `TR-012`–`TR-046` |
| [Sessions, state and shared hardware](openhidbus-protocol.md#sessions-and-channel-state) | `US-*`, `LC-018`, `LC-025`, `LC-030`–`LC-035`, `LC-037`, `LC-059` |
| [Channel and System Reset](openhidbus-protocol.md#reset) and [System Reset report](openhidbus-protocol.md#system-reset-report-0x02) | `RC-*` |
| [Device Identity and discovery](openhidbus-protocol.md#device-identity-report-0x01) | `DI-*` |
| [I²C requirements](openhidbus-protocol.md#i²c) | `I2-*` |
| [SPI requirements](openhidbus-protocol.md#spi) | `SP-*` |
| [Security and untrusted-input requirements](openhidbus-protocol.md#security) | Malformed-report `DI-*` and `TR-*` cases; logging and access behavior remains host implementation evidence |

An executable conversion MUST preserve this traceability per case. A scenario
may link to several requirements, and a requirement may need several cases.
The approved traceability record MUST link each individual normative paragraph
to at least one concrete scenario ID, or include a reviewed reason why no case
applies. Wildcard ranges in the map above identify ownership for drafting;
they do not satisfy requirement-level traceability by themselves.

When the protocol is revised, the approval check MUST report:

- changed or removed requirement anchors;
- new anchors without scenarios;
- scenarios whose inputs or expected results changed; and
- obsolete scenarios retained only for historical reference.

### Execution metadata

Each executable case MUST define definition-time and run-time fields. The
fields marked "definition" are fixed in the approved vector; those marked
"run" are recorded for each execution:

| Field | Stage | Required meaning |
| --- | --- | --- |
| `profiles` | Definition | One or more applicable profiles from the table above |
| `primary_profile` | Definition | Primary applicable profile; required when `profiles` contains more than one entry |
| `roles` | Definition | `host`, `device` or `combined`, including the implementation side that produces each assertion |
| `required` | Definition | `true` for each applicable profile or `false` with a reviewed `not_applicable_reason` |
| `not_applicable_reason` | Definition | Reviewed reason and affected profile; required when `required` is false |
| `protocol_revision` | Definition | Protocol version and repository revision |
| `scenario_id` | Definition | Stable ID from this plan |
| `requirements` | Definition | Linked protocol section anchors |
| `preconditions` | Definition | Session, channel state, capabilities, limits, prior `seq`, counters and fixture |
| `stimulus` | Definition | Exact report, frame sequence, control transfer, timing event or bus stimulus |
| `observation` | Definition | Ordered observable output, state, counters and bus effects |
| `window` | Definition | Finite polling/observation interval and event that starts it |
| `expected` | Definition | Exact pass, failure, stall, discard or transport-failure result |
| `definition_evidence` | Definition | Independent review of expected bytes, reviewers and reviewed baseline revision |
| `outcome` | Run | `pass`, `fail`, `skip` or `not_applicable`, with no other success-shaped value |
| `outcome_reason` | Run | Reviewed `skip` or `not_applicable` reason; for `not_applicable`, reference `not_applicable_reason` |
| `result_evidence` | Run | Run log, capture, byte trace or artifact location and hash |

“Eventually” scenarios require a finite `window` in the executable baseline.
OS-, USB-stack-, hub-, controller- and backend-dependent scenarios MUST name
those variables in `preconditions`.

`definition_evidence` is required before a vector is approved. A `pass` or
`fail` result requires `result_evidence`; deterministic in-memory runs may
embed the structured result and runner revision, but must identify the executed
artifact or a reproducible command and result hash.

Every run attempt remains a separate record. A rerun MUST reference earlier
attempts for the same scenario and environment by run identifier. It may
supersede a prior result for the profile claim only when the rerun conditions
and reason are recorded; it MUST NOT silently replace or erase an earlier
attempt.

A run-level record MUST also identify:

- tool and implementation revisions;
- operating system, USB stack, backend, host controller and hubs when present;
- board, controller, firmware and peripheral fixture when present;
- profiles and primary profile, plus protocol and scenario-plan revisions;
- UTC execution time and time base used by `window`;
- case totals by outcome; and
- omitted or non-applicable cases with reasons.

The top-level conformance record MUST contain these fields:

```text
record_version
protocol_version
protocol_revision
scenario_plan_revision
profiles
primary_profile
implementation_revision
environment
started_at
completed_at
case_results
counts
evidence_index
claim
```

`counts` records passed, failed, skipped and not-applicable totals over the
cases required for the selected `primary_profile`. It MUST also retain
separate complete-run totals so omitted, skipped or `not_applicable` cases
cannot disappear from a percentage or claim.
`environment` names the backend, operating system, USB path, board, firmware,
controller, fixture and tool revisions that apply to the selected profile.
`case_results` uses the same definition/result evidence separation. This
record defines the minimum content; `record_version` changes only when this
record structure or its field meanings change. A future schema may add fields.

### Vector envelope

One machine-readable vector MUST contain the definition-stage fields listed
above. A byte-vector `stimulus` or `expected`
value MUST preserve a complete 64-byte HID report, report boundary and byte
order. The complete result also records the expected channel state, committed
clock, counters, partial counts and bus activity.

Keep normative requirement text and executable expectations separate: the
protocol owns the rule; the vector records one test instance of it.

Every complete byte vector MUST specify:

- canonical report ID and the complete 64-byte report;
- frame flags, index, length and message boundary for each fragment;
- advertised reports, capabilities, limits and starting INFO snapshot;
- session, channel state, committed clock, prior `seq` and counter snapshot;
- expected output or response report bytes;
- final state, counters and partial counts; and
- expected bus stimulus and absence of unintended activity.

Where a scenario combines several values or outcomes, the approved baseline
MUST use stable subcase IDs such as `SP-019.0` through `SP-019.3`. Each subcase
has one primary assertion. A parent ID remains a stable grouping label and is
not itself a passing result unless its own vector is defined. Until the
executable baseline expands them, the compound cases remain draft planning
entries, not approved vectors.

The machine-readable baseline, rather than this Markdown plan, MUST populate
`roles`, `profiles`, `required`, requirement anchors, `definition_evidence`
and subcases for every case. This document defines the required structure but
does not claim that the assignments have been completed.

### Approval stages

The following stages are separate and cumulative:

1. **Scenario-plan approval:** The scenario inventory and its traceability,
   profile and metadata rules are reviewed.
2. **Executable-baseline approval:** Machine-readable cases satisfy the
   approval gate below and are independently reviewed.
3. **Implementation run:** One named implementation or environment executes
   the approved baseline and records case outcomes and evidence.
4. **Profile claim:** A completed run satisfies all required cases for one
   profile and issues only that profile's permitted claim.

Advancing one stage does not imply that any later stage is complete.

### Approval gate

The executable v1 baseline is approved only when:

1. every profile and role assignment is complete;
2. every normative protocol anchor has explicit traceability;
3. every executable case has complete preconditions, stimulus, finite
   observation rules, exact expectations and a machine-readable representation;
4. all required wire cases have independently reviewed expected bytes; and
5. the baseline revision is frozen independently of implementation revisions.

This plan can define the gate, but an executable v1 suite and recorded results
remain separate deliverables. No document-only review establishes v1
conformance.

## Report and message examples

These examples illustrate encodings and are not executable conformance vectors.
They are not approved baseline inputs until converted into a machine-readable
case with the metadata, evidence, complete state and finite observation rules
defined above.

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
vector shows the same session in state 3 at a 1 MHz clock:

- I²C 0, `session_id = 1`:
  `20 07 03 01 00 01 00 01 fe 03 a0 86 01 00 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- I²C 1, `session_id = 1`:
  `22 07 03 01 00 01 00 01 fe 03 a0 86 01 00 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- I²C 0, mismatched `session_id = 2`:
  `20 07 03 01 00 01 00 01 fe 03 a0 86 01 00 0a 00 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 02 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- SPI 0, `session_id = 1`:
  `40 f1 03 01 01 80 00 80 00 80 00 fe 03 40 42 0f 00 40 42 0f 00 00 2d 31 01 e8 03 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00`

## Scenarios

### Transport

Test [eventual delivery](openhidbus-protocol.md#interface-and-endpoints)
separately from the [host's deadline](openhidbus-protocol.md#time-limits).
A backend timeout alone cannot establish that the adapter missed its
preparation deadline or failed to deliver a ready frame.

| ID | Case | Expected behavior |
| --- | --- | --- |
| TR-001 | A 60-byte message, or a 61-byte message | One frame; or two frames with fragment lengths 60 and 1 |
| TR-002 | Initialized, nonzero unused fragment bytes | Ignore them when reassembling the message |
| TR-003 | Output continuation skips, repeats or reverses a frame index | Discard the partial message and offending frame; wait for START |
| TR-004 | An incomplete Output message waits without another frame or session end | Retain it without an assembly timer; accept a valid next continuation |
| TR-005 | Valid Output START arrives during a partial request | Drop the partial request and begin the new one |
| TR-006 | Wrong-length Input report identifying an advertised channel during a partial response | Discard the report and partial response, stop Output on that channel, and report the failure and any unknown completion |
| TR-007 | Input report with an unadvertised ID while requests are outstanding | Stop Output on the interface, discard all partial Input messages, and report every unresolved request as completion unknown; later Input does not resolve them |
| TR-008 | Invalid or out-of-order Input frame on an advertised channel | Discard the frame and any partial response, stop Output on that channel, and report the failure and any unknown completion |
| TR-009 | Input START arrives while a partial Input response exists | Discard both messages, stop Output on that channel, and report the outstanding request as completion unknown |
| TR-010 | Complete Input message is shorter than the 10-byte common header | Do not correlate partial fields; stop Output on that channel and report the outstanding outcome as unknown |
| TR-011 | Output ordering fails on a channel | Publish state 1 and discard its Output until a new USB session; send no response, not even `CONTROLLER_INHIBITED` |
| TR-012 | A response frame remains ready while other channels send, under the active-session and transport conditions for Input fairness | Send no more than one frame from each other channel before serving the waiting frame |
| TR-013 | A response remains ready in an active session, the adapter is not rebooting, the channel has no adapter-side transport failure, USB is working and unsuspended, and the host reads | Eventually send the waiting frame |
| TR-014 | Input START or continuation arrives on an active channel with no outstanding request | Stop Output on that channel immediately; do not retain the unsolicited partial response |
| TR-015 | `GET_REPORT(Feature)` requests fewer than 64 data bytes | Stall the request |
| TR-016 | Malformed report ID, length or payload is received on a data endpoint | Discard or reject in-band; do not halt the interrupt endpoint |
| TR-017 | USB endpoint halt occurs | Stop Output on every channel, discard partial Input, treat unresolved requests as completion unknown and begin a new USB session before further use |
| TR-018 | Control request reads or writes stream data reports | Stall `GET_REPORT(Input)` and `SET_REPORT(Output)` |
| TR-019 | Feature read, a write to Identity or INFO, or an idle or protocol class request | Feature reads return a snapshot; writes to Identity or INFO stall; none of these requests change OHBP state |
| TR-020 | Feature `GET_REPORT` or `SET_REPORT(0x02)` arrives during a multi-second transfer or wedged bus | Answer or complete the status stage promptly on the control endpoint without waiting for active bus work or channel locks |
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
| TR-039 | Three channels each allow 18-frame responses and the selected Input queue has fewer than 54 free reports after accounting for already buffered Input | Do not admit all three requests; send serially or prove additional capacity |
| TR-040 | A selected HID backend supplies an Input report ID separately from a 63-byte payload | Reconstruct a 64-byte canonical data report once, then validate byte 0 as the channel report ID |
| TR-041 | A selected HID backend already includes the report ID in its 64-byte buffer | Validate the existing byte 0; do not prepend or remove another byte |
| TR-042 | Feature request arrives while a channel owns the shared-controller mutex and bus cleanup is pending | Complete or stall the control request without waiting for the mutex, cleanup or DMA completion |
| TR-043 | Some response frames are committed to the IN endpoint, then endpoint queueing fails | Publish the adapter-side transport failure for that channel, stop further Input and Output there, and preserve the per-channel boundary |
| TR-044 | Firmware advertises a channel `max_message_size` but has no retained buffer large enough for that complete partial message and suspend preservation | Reject the configuration before publishing INFO; do not advertise unsupported capacity |
| TR-045 | A selected HID backend supplies a Feature report ID separately from a 63-byte payload | Reconstruct a 64-byte canonical Feature report and validate its expected report ID |
| TR-046 | A backend returns neither a canonical 64-byte buffer nor 63 bytes plus a separate ID | Reject the report before framing or correlation |
| TR-047 | A host backend closes the handle or reports confirmed disconnect while requests are outstanding | Treat every dependent request as completion unknown, stop use of the old handle and recover through a new session |
| TR-048 | The backend reports an Input queue overflow while responses on channels A and B may be outstanding | Treat both channels as transport failures and require a new session before reuse |

### Request lifecycle

| ID | Case | Expected behavior |
| --- | --- | --- |
| LC-001 | Output arrives while the request is executing or before its final response frame is committed to the IN endpoint | Discard it without response or later execution |
| LC-002 | Output arrives after the host validated the complete response, before firmware handles the IN-complete event | Accept it as the next request |
| LC-003 | Complete channel-reset request arrives during an active bus transaction | Discard it without aborting the transaction or executing the reset later |
| LC-004 | Complete request with a short header or zero `seq`, then a valid request after `operation_ms` in an adapter-side test | Discard the first request without execution or a response; process the second normally |
| LC-005 | Remembered `seq` and malformed command data | Return `DUPLICATE` before command-specific validation |
| LC-006 | Unknown command and otherwise malformed command data | Return `UNKNOWN_COMMAND` before command-specific validation |
| LC-007 | A non-duplicate request receives a pre-execution rejection, then its `seq` is reused | Remember the rejected request's `seq`; return `DUPLICATE` for the reuse |
| LC-008 | Host receives `DUPLICATE` for a request sequence used earlier | This copy did not execute; the earlier request may have |
| LC-009 | Complete response has the wrong `seq` or `cmd` | Stop Output on that channel and report any outstanding completion as unknown |
| LC-010 | Response arrives when the host has no outstanding request on an active channel | Treat it as a transport failure and stop Output on that channel |
| LC-011 | Request waits for a shared resource until the adapter's cutoff | Return `RESOURCE_BUSY` with zero counts; do not start the command; leave INFO state unchanged and prepare the response within `operation_ms` |
| LC-012 | I²C request has entered execution and waits for bus acquisition until the cutoff before START | Return `BUS_BUSY` with zero progress if safe cleanup is established |
| LC-013 | SPI request has entered execution but times out before attempting select assertion | Return `BUS_TIMEOUT` with zero progress if safe cleanup is established |
| LC-014 | Clock or reset response uses a nonzero request `target` | Echo `target` unchanged in the response |
| LC-015 | Request status field is nonzero | Ignore it for execution; a valid request executes normally |
| LC-016 | A response is ready while its channel is inhibited | Do not delay it solely because the channel is inhibited |
| LC-017 | Interleave frames of two multi-frame requests on independent channels using the same `seq` | Reassemble each request separately and match each response to its channel |
| LC-018 | Shared hardware becomes unsafe, including when a dependent channel has a prepared response that would normally leave it operational | Publish state 1 for every dependent channel; the prepared response does not restore state 0. Unrelated channels continue |
| LC-019 | Response differs from its request in channel, `seq`, `cmd` or `target`, or breaks a status, length, count or data rule | Treat it as a transport failure |
| LC-020 | Clock or reset target does not match the request echo | Treat an echoed target mismatch as a transport failure |
| LC-021 | Host detects an invalid status for a clock or reset command | Treat it as a transport failure; do not treat the invalid family status as a bus result |
| LC-022 | I²C clock response contains `ADDRESS_NACK` or `DATA_NACK` | Reject as invalid status applicability |
| LC-023 | SPI clock or reset response contains a bus-specific I²C status | Reject as invalid status applicability |
| LC-024 | Valid `INTERNAL` response to a transfer or clock request | Do not replay. The stream is still usable, and the channel stays in state 1 until a reset succeeds |
| LC-025 | Shared resource becomes unsafe while a request waits for it | Return `CONTROLLER_INHIBITED` with zero counts before bus setup |
| LC-026 | Channel reset and existing counters | Keep every counter value; increment only for confirmed events |
| LC-027 | An execution fault response is prepared but lost in transport, or transport fails without a fault response | Increment `counter_faults` once in the first case and not at all in the second; pre-execution rejections and `BUS_BUSY` also do not count |
| LC-029 | `seq` 1 follows `seq` `0xffff` | Accept the request normally |
| LC-030 | Channel shares an unsafe resource and is reset while another dependent channel is still unsafe | The reset does not succeed; every dependent channel remains inhibited |
| LC-031 | Inhibited channel with intact stream receives a valid transfer or clock command | Return `CONTROLLER_INHIBITED` without execution |
| LC-032 | Shared controller switches from channel A at 100 kHz to B at 400 kHz and back | A's next transfer uses its routing and 100 kHz; B's committed clock stays at 400 kHz |
| LC-033 | Ready channel A's shared-controller setup fails because its committed clock or routing cannot be confirmed; cleanup is safe and shared hardware remains safe | No bus activity; return `BUS_ERROR` with zero progress and state 0 or 1. `counter_faults` increments; I²C `counter_transactions` does not |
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
| LC-050 | A clock or reset returns `OK`, but INFO cannot confirm the expected session, ready state and committed clock | Do not start a transfer or exchange on that channel until it is recovered and confirmed |
| LC-051 | A clock or reset returns `OK`, and INFO confirms the expected session, ready state and committed clock | A transfer or exchange may proceed on that channel |
| LC-052 | A clock or reset returns `OK` and the host wants to send another request on that channel | Read INFO and check the expected session, state and clock first |
| LC-053 | A `DUPLICATE` response follows an earlier possible copy of the same operation whose outcome is unknown | The present copy did not execute; the operation remains completion unknown and is not replayed automatically |
| LC-054 | A new owner's request gets `DUPLICATE`, and the earlier request is known to be unrelated | The new request did not execute; its outcome is not made unknown by the earlier request |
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
| LC-070 | USB callback completion needs a channel lock during active bus cleanup | Return from the callback without waiting; completion cannot corrupt the channel or delay bounded cleanup |
| LC-071 | Confirmed bus bytes and a state transition occur while an INFO read is copying counters | The reader receives either the complete before-generation or after-generation snapshot; no counter or state field can come from the other generation |
| LC-072 | Counter publication reaches the response-preparation budget | The adapter has already bounded this work in its advertised `operation_ms`; it must not silently omit increments or publish the response first |
| LC-073 | INFO read overlaps a wrapping counter commit from `0xffffffff` to zero, except for the saturating reset counter | Return either the complete pre-wrap or complete post-wrap snapshot; never a mixed generation |
| LC-074 | A response remains in the delivery scheduler while its last frame is not yet committed | Preserve the complete response or immutable remaining source data; do not reuse its storage |
| LC-075 | A USB callback uses a short, non-waiting critical section to copy a stable state bit and then queues work | The callback completes without waiting for another task, interrupt or peripheral |
| LC-076 | A new process takes over a cleanly verified session without the previous `seq`; its first request receives `DUPLICATE` | The request did not run. Advance to another value after accounting for the earlier sequence, then recover normally |
| LC-077 | A backend read call times out while the reader still has outstanding requests and Input could arrive later | Keep the requests outstanding and continue bounded reads; the call timeout alone does not release channel state |
| LC-078 | A complete response is received by the asynchronous reader | Keep the per-channel request outstanding until frame reassembly, correlation and response validation succeed, then publish the result |
| LC-079 | Host treats a lower, equal or higher `seq` across a restart as a durable request identifier | Reject that host interpretation; `seq` is only a per-channel correlation value and cannot fence stale traffic by itself |

### Discovery and INFO

| ID | Case | Expected behavior |
| --- | --- | --- |
| DI-001 | `SET_REPORT` to channel INFO | Stall the write without changing the channel or starting bus work |
| DI-002 | INFO `max_message_size` of 13, 14, 1022 or 1023 | Reject 13 and 1023; accept 14 and 1022 only if all other limits are valid |
| DI-003 | INFO fails any check in its bus's validation list | Exclude that channel; other channels remain usable |
| DI-004 | Device Identity signature or version is unsupported | Reject discovery and do not read or use channel INFO |
| DI-005 | Descriptor channel count differs from Identity channel count | Reject the candidate interface before bus access |
| DI-006 | Identity firmware name or serial number differs across candidates | Do not infer protocol compatibility; use signature, version and capabilities |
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
| I2-003 | I²C clock request is unsupported | Return `UNSUPPORTED`; preserve the previous `clock_hz` |
| I2-004 | I²C receives command `0x21` with a valid clock payload | Process it as the clock command |
| I2-005 | I²C receives command `0x22` with an empty command payload | Process it as the reset command |
| I2-006 | Successful I²C read of one or more bytes | ACK all preceding data bytes, then NACK the last byte before STOP |
| I2-007 | Seven-bit write address is NACKed | Return `ADDRESS_NACK` with zero response write and read counts, whatever `write_count` was requested |
| I2-008 | Ten-bit initial address is NACKed on its second byte | Return `ADDRESS_NACK` with zero write and read counts |
| I2-009 | Standalone ten-bit read header is NACKed after repeated START | Return `ADDRESS_NACK` with zero write and read counts |
| I2-010 | I²C probe address is NACKed | Return `ADDRESS_NACK` with zero write and read counts |
| I2-011 | I²C probe address is ACKed and STOP succeeds | Return `OK` with zero write and read counts |
| I2-012 | Ten-bit write-read rejects the read header after repeated START | Return `ADDRESS_NACK`, full requested write count and zero read count |
| I2-013 | I²C write data byte is NACKed after ACKed bytes | Return `DATA_NACK`, the confirmed write prefix and zero read count |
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

### SPI

| ID | Case | Expected behavior |
| --- | --- | --- |
| SP-001 | SPI INFO has `max_exchange = 1`, `max_write = 1`, `max_read = 1`, `min_hz = 1000`, `operation_ms = 1` | Reject INFO: one byte needs at least 8 ms of nominal clocking |
| SP-002 | SPI INFO has `max_exchange = 1`, `max_write = 1`, `max_read = 1`, `min_hz = 1000`, `operation_ms = 8` | The nominal inequality passes; the adapter must still meet the cutoff and cleanup requirements |
| SP-003 | SPI receives command `0x41` with a valid clock payload | Process it as the clock command |
| SP-004 | SPI receives command `0x42` with an empty command payload | Process it as the reset command |
| SP-005 | SPI clock request and OK/error response lengths | Request and OK are 14 message bytes; error is 10 message bytes |
| SP-006 | Ceiling reaches `max_hz` but OK returns a lower rate | Reject the response; test intermediate optimality separately against controller rates |
| SP-007 | SPI reset request and response lengths | Request and response are exactly 10 message bytes |
| SP-008 | SPI execution fault with reliable receive prefix | Return the prefix as exactly `read_count` and `write_count` only for confirmed clocks |
| SP-009 | SPI write progress is unknown | Use `0xffff` only for an active write with unknown confirmed progress |
| SP-010 | SPI exchange returns when `read_count < write_count` in full duplex | Retain only requested reliable receive positions; discard later receive samples |
| SP-011 | SPI direction count or `max_exchange` is exceeded | Reject before select assertion with `LIMIT` |
| SP-012 | SPI mode is not advertised | Return `UNSUPPORTED` before select assertion |
| SP-013 | SPI chip-select index is unknown | Return `INVALID` before select assertion |
| SP-014 | SPI select assertion fails before the first 8 clocks | Return no reliable receive bytes and `read_count = 0` |
| SP-015 | SPI exchange fails after the final byte is reliably sampled | Return the received prefix; use `BUS_TIMEOUT` or `BUS_ERROR` after safe cleanup, or `INTERNAL` if cleanup or select deassertion fails |
| SP-016 | SPI read-only exchange transmits fill | Do not increment `write_count`; retain only reliable received bytes |
| SP-017 | SPI request has both counts zero | Return `INVALID` before select assertion |
| SP-018 | SPI exchange count is nonzero but exceeds a limit | Return `LIMIT` before select assertion |
| SP-019 | SPI mode 0, 1, 2 or 3 | Use the specified idle level and sample edge; present MOSI on the opposite edge, except for the first CPHA-0 bit before the first edge; one byte has eight complete cycles |
| SP-020 | SPI select setup, hold and inter-byte gaps vary by board | All are valid; the host does not require continuous clocks |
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
| US-014 | Suspend interrupts I²C acquisition before START | Prepare `BUS_BUSY` with no progress if cleanup succeeds |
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
| US-053 | A new owner has exclusive ownership and can establish that no earlier request can execute or arrive and no earlier response can be mistaken for its own | It may use the current session, subject to discovery and channel recovery rules |
| US-054 | An executing operation continues during suspend | Count its execution, cleanup and response preparation time toward `operation_ms`; preserve any prepared response until resume |
| US-055 | A complete request is accepted, retained unstarted, and USB suspends with 5 ms remaining | Preserve the request, channel busy state and 5 ms deadline; resume validation after resume without `BUS_TIMEOUT` solely from suspend |
| US-056 | Suspend occurs after a partial Output message has been accepted and the session remains active | Preserve the assembly state, channel boundary and remaining reports until resume |
| US-057 | Pending OUT and IN DMA and a stale completion callback exist when the session ends | Fence the endpoint and DMA, invalidate the callbacks and publish no old output, response or state in the new session |
| US-058 | One stale IN-complete callback arrives after new-session work has started | Tag or fence the callback so it cannot clear a new busy state, advance a frame pointer or publish old response state |

### Clock and recovery

| ID | Case | Expected behavior |
| --- | --- | --- |
| RC-001 | `counter_resets < 0xffffffff` and reset establishes the safe state and verifies the clock | Publish the incremented `counter_resets` and state 0, or state 3 if no clock command has succeeded in this session; then return `OK` |
| RC-002 | Successful reset completes and INFO has a changed `session_id` | Do not rely on the reset result for the new session; stop all channels, mark unresolved work unknown and restart discovery |
| RC-004 | Reset cannot restore or verify the clock | Publish state 1 and return `BUS_ERROR` if cleanup is safe |
| RC-005 | Clock or reset execution starts and then fails | Increment `counter_controls` and `counter_faults`, whether or not the response is delivered |
| RC-006 | Host has an I²C or SPI operation with unknown completion | Do not replay. After a transport failure, send nothing on the channel until a new session; after a valid `INTERNAL`, a channel reset can be sent |
| RC-007 | Reset after `counter_resets` reaches `0xffffffff` | A successful reset leaves the counter saturated |
| RC-008 | Inhibited channel receives a reset that cannot be attempted safely | Return `CONTROLLER_INHIBITED` without executing the reset; the channel remains inhibited |
| RC-009 | Reset fails after execution begins | Publish state 1 before the error response; increment `counter_controls` and `counter_faults`, not `counter_resets` |
| RC-010 | Reset reaches its execution cutoff | Publish state 1; return `BUS_TIMEOUT` if cleanup is safe, otherwise `INTERNAL` |
| RC-011 | Lost response or timeout | Stop sending on the channel, including channel reset; report completion unknown without replay; recover with a system reboot or another new USB session |
| RC-012 | System Reset report `0x02` receives action `0x01` | Accept when the status stage completes, then detach, restart and reattach in a new session |
| RC-013 | Status stage interrupted before adapter confirms completion | Discard the pending reboot; handle any independent session end normally |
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
| RC-036 | Inhibited channel after reboot | Stays in state 1 until a reset succeeds, then state 3 until a clock command succeeds |
| RC-038 | An otherwise valid, non-duplicate transfer or exchange reaches a channel in state 3 | Return `CLOCK_NOT_SET` with zero counts; no bus activity |
| RC-039 | First clock command selects the rate INFO already reports | Accept it and publish state 0 |
| RC-042 | INFO read during a state, clock or session change | Return one consistent snapshot, never a mix of old and new values |
| RC-043 | Channel reset while in state 3 | Execute it; on success return `OK` and publish state 3 |
| RC-044 | Inhibited channel in a new session receives a transfer | Return `CONTROLLER_INHIBITED`, which takes precedence over `CLOCK_NOT_SET` |
| RC-045 | Clock or reset response contains `CLOCK_NOT_SET` | Reject as invalid status applicability |
| RC-047 | A channel reset succeeds while INFO still reports state 2 | Publish state 0 if the clock was set in this session, otherwise state 3, before making the `OK` response available |
| RC-049 | Status stage completes and the adapter accepts reboot | Change report `0x02` status to `Rebooting` between acceptance and detach; all successful reads during that interval return that status |
| RC-050 | System Reset write may have been accepted but its completion is unknown | Do not repeat the reboot write in the same session |
| RC-051 | An adapter returns after reboot but its identity as the intended adapter cannot be established | Do not use it |
| RC-052 | Discovery keeps seeing inconsistent sessions, or the adapter does not return after reboot | Stop after the finite discovery time limit or reboot wait, respectively |
| RC-053 | System Reset occurs while the USB host and path remain operational | The host USB stack registers removal of the pre-reboot device before enumerating the returning device; an application notification is not required |
| RC-054 | A complete short-header or zero-`seq` request reaches the processing deadline | Discard it and send no response; a later valid request is processed normally |
| RC-055 | A channel reset reaches its execution cutoff while INFO reports state 2 and cleanup succeeds | Publish state 1 before making the `BUS_TIMEOUT` response available |
| RC-056 | An exclusively owning host is authorized to reboot after a channel response is lost, and no earlier System Reset write can still arrive or has uncertain acceptance in this session | Stop channel Output and permit System Reset; keep unresolved requests completion unknown and exclude old traffic before using the new session |
| RC-057 | An earlier System Reset write may still arrive, or its acceptance is uncertain in the current session | Do not issue another System Reset write; wait for a new session or use another recovery method |
| RC-058 | An exclusively owning new host is authorized to reboot after a previous owner crashed; earlier channel traffic is uncertain but no earlier System Reset write can still arrive or has uncertain acceptance in this session | Permit System Reset without using the affected stream; keep unresolved requests completion unknown and exclude old traffic before using the new session |
| RC-059 | The host's own policy does not permit a recovery reboot | Do not issue System Reset; OHBP itself provides no host authorization |
| RC-060 | A reboot write has uncertain acceptance and an independent USB reset starts a new session | Do not replay the write automatically. A new reboot requires rediscovery, exclusive ownership, policy authorization, stopped channel Output and confirmation that no earlier reboot write can arrive |
| RC-061 | A valid System Reset data stage completes, but its USB status stage has not completed | Retain or queue the accepted request without starting bus teardown or reboot |
| RC-062 | Accepted System Reset status stage completes while bus cleanup remains stuck beyond its finite bound | Continue endpoint/DMA teardown and reboot without waiting for the bus |
