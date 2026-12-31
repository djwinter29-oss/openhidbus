# OpenHIDBus architecture

OpenHIDBus carries I²C and SPI operations over USB HID. This overview explains
the shared design; the [protocol reference](../reference/openhidbus-protocol.md)
defines the wire. Protocol, host libraries, CLI and firmware
[release together](../../README.md#release-policy).

![Proposed OHBP architecture: host CLI tools use language APIs over a shared HID backend. Channel handles own per-channel operation state; the backend coordinates shared report I/O.](../diagrams/architecture-system.svg)

## System responsibilities

- **[Host](host-architecture.md):** Thin language libraries expose bounded
  I²C/SPI operations and adapter control over one Backend. Channel calls are
  serialized per channel; CLIs use the same library.
- **[Device](device-architecture.md):** The adapter manages USB, channels
  and shared resources; platform code drives the hardware. The protocol is
  independent of MCU, SDK and operating system. See the
  [firmware snapshot](../../firmware/implementation-status.md) for what exists today.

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
| [Frame stream](../reference/openhidbus-protocol.md#frames) | Host channel logic and the adapter USB owner manage framing and bounded reassembly per channel and direction. |
| [Messages](../reference/openhidbus-protocol.md#messages) | Channel logic validates complete messages and applies I²C or SPI semantics. Frame boundaries do not split bus transactions. |
| Backend and channel | One Backend owns the HID interface and routes shared endpoint I/O. Channel APIs share per-channel state and may progress independently where hardware permits; see the [host design](host-architecture.md). |
| Adapter control | AdapterControl obtains identity and reset status only from Feature reports `0x01` and `0x02`; its separate explicit System Reset action writes report `0x02`. It does not read channel INFO or probe a bus. |

### Channel streams

Each channel sends requests and receives responses on its data report ID;
INFO uses a separate Feature report. Host and device responsibilities are
described in the [host design](host-architecture.md) and
[device design](device-architecture.md). The
[protocol reference](../reference/openhidbus-protocol.md) defines commands,
encodings, transaction boundaries and statuses.

## Protocol coverage

This map locates architecture responsibilities, not wire definitions or
evidence of conformance. The protocol and its independent host and device
references govern the details; the
[conformance coverage map](../reference/openhidbus-conformance.md#requirement-coverage)
maps requirements to test scenarios.

| Protocol area | Host design | Device design |
| --- | --- | --- |
| [USB binding, reports and descriptors](../reference/openhidbus-protocol.md#usb-hid-binding) | [Layers and backend](host-architecture.md#layers) | [USB abstraction](device-architecture.md#usb-abstraction-and-backend) |
| [Identity and discovery](../reference/openhidbus-protocol.md#device-identity-report-0x01), including INFO | [Adapter control and information](host-architecture.md#adapter-control-and-information) | [Session ownership](device-architecture.md#state-concurrency-and-lifecycle) |
| [Frames](../reference/openhidbus-protocol.md#frames) and [messages](../reference/openhidbus-protocol.md#messages) | [Request and response flow](host-architecture.md#request-and-response-flow) | [Request and response flow](device-architecture.md#request-and-response-flow) |
| [Requests, statuses, sequences, deadlines and transport failures](../reference/openhidbus-protocol.md#requests-and-responses) | [Request flow](host-architecture.md#request-and-response-flow) and [failures](host-architecture.md#errors-and-recovery) | [Task handoff](device-architecture.md#task-ownership-and-handoff) and [failures](device-architecture.md#failures-reset-and-safe-state) |
| [Sessions, channel state, shared hardware and suspend](../reference/openhidbus-protocol.md#sessions-and-channel-state) | [Opening and ownership](host-architecture.md#opening-and-ownership) and [backend admission](host-architecture.md#backend-admission-and-verification) | [State, concurrency and lifecycle](device-architecture.md#state-concurrency-and-lifecycle) |
| [Counters](../reference/openhidbus-protocol.md#counters) | [Adapter information](host-architecture.md#adapter-control-and-information) | [Task handoff](device-architecture.md#task-ownership-and-handoff) and [observability](device-architecture.md#security-observability-and-deployment) |
| [Channel reset](../reference/openhidbus-protocol.md#channel-reset) and [System Reset](../reference/openhidbus-protocol.md#system-reset-report-0x02) | [Channel restrictions](host-architecture.md#channel-reset-and-restrictions); native channel handles may expose caller-directed Channel Reset, while adapter System Reset remains explicit | [Reset and safe state](device-architecture.md#failures-reset-and-safe-state) |
| [I²C INFO, clock and transfers](../reference/openhidbus-protocol.md#i²c), including probes and count-prefixed reads | [I²C channel](host-architecture.md#i2c-channel) | [Bus capability boundaries](device-architecture.md#bus-capability-boundaries) |
| [SPI INFO, configuration, clock and exchanges](../reference/openhidbus-protocol.md#spi), including select, three-wire and delays | [SPI channel](host-architecture.md#spi-channel) | [Bus capability boundaries](device-architecture.md#bus-capability-boundaries) and [safe state](device-architecture.md#bus-abort-and-safe-state) |
| [Security](../reference/openhidbus-protocol.md#security) | [Ownership](host-architecture.md#opening-and-ownership) and [errors](host-architecture.md#errors-and-recovery) | [Security and observability](device-architecture.md#security-observability-and-deployment) |

### Verification sources

Use the [conformance catalog](../reference/openhidbus-conformance.md) for wire
scenarios, [host target checks](host-architecture.md#design-verification-scenarios)
for host API behavior, and the [architecture evidence record](../evidence/architecture-evidence.md)
for recorded results.

The host ownership entries and assignments in this table are archival. Current
test assignments and results are maintained separately in the
[architecture evidence record](../evidence/architecture-evidence.md).

<details>
<summary>Archived pre-simplification acceptance cases</summary>

#### Cross-component acceptance cases

These archival cases are not current host target requirements, new wire
requirements or recorded results.

| Case | Accountable owner | Acceptance condition |
| --- | --- | --- |
| Reboot confirmation ([RC-049, RC-051](../reference/openhidbus-conformance.md#clock-and-recovery)) | Host session owner, with backend status-read ordering | Delay a pre-acceptance `Ready` result until after reset acceptance, and separately until after `Rebooting`. Neither unblocks Output. A fresh, correctly ordered `Ready` from the re-identified adapter can confirm restart; still apply old-traffic checks. |
| Ordinary USB session cutover ([US-026, US-057](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)) | Device session owner, with USB backend and platform driver | Accept repeated configuration or same alternate setting with queued OUT, armed IN and a deferred hardware start. No old frame, deferred start or late result crosses the boundary. Publish the new snapshot without waiting for cleanup; retain old storage until fenced. Newly delivered OUT is checked against the new session. |
| Channel-reset entry and success ([LC-083 to LC-086, LC-100, LC-103](../reference/openhidbus-conformance.md#request-lifecycle)) | Device channel task, with resource coordinator | Read INFO while waiting and at execution entry. Waiting does not publish state 2 or count a control; entry publishes both before recovery. Inject an unsafe event immediately before the success decision, after success but before response preparation, and after preparation. Require renewed safety and settings confirmation or a failure in the first case; keep `OK` unchanged and publish inhibition in the latter two. A successful reset does not clear inhibition on affected peers. |
| Bounded post-command INFO ([LC-050](../reference/openhidbus-conformance.md#request-lifecycle)) | Host session owner, with Feature I/O backend | A blocked check after a committed `OK` returns `OK` plus a failed check at the verification limit and blocks further requests. A late read cannot unblock them. A later safe, bounded read can satisfy the original expectations; no command is resent. |
| Verified handover ([US-053](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)) | Host session owner, with the handing-over owner | With matching numeric clocks on inhibited channels, exercise known clock-set, known unset and missing histories. Verify state 0 or 3 as appropriate after an authorized reset; refuse the attempt when clock history is missing. In the verified cases, preserve pending expectations and restrictions and avoid repeating the preceding sequence. Compare otherwise eligible ready channels with and without a prior transport failure: only the clean history permits verified same-session handover. |
| Transport failure during execution ([LC-098](../reference/openhidbus-conformance.md#request-lifecycle)) | Device channel task, with USB owner, resource coordinator and driver | Inject failure before entry, after partial bus progress but before preparation, and after preparation. In the first case no bus work starts; in the second no response-derived counts accrue; in the third committed counts remain. A peer can acquire the shared controller only after safe release; unsafe cleanup inhibits dependent channels. |
| Competing adapter resets and quarantine takeover ([RC-057, RC-060](../reference/openhidbus-conformance.md#clock-and-recovery)) | Host session's adapter-wide reset owner | Race two System Reset callers, including one from a management handle. Reject competing calls while the first owner is active. After an uncertain System Reset returns and transfers ownership to quarantine, reject a second System Reset and keep the Output barrier and earlier-write evidence. Hosts issue no OS-level USB reset; neither opening another handle nor an observed re-enumeration permits reuse by itself. |
| Physical health across cutover ([US-026, US-057](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)) | Device resource coordinator, with session owner and platform driver | End the session during a shared-controller operation. Read new INFO before cleanup finishes, then fail cleanup while a dependent channel tries to enter execution. Dependent channels remain inhibited and no new bus work starts; old command results, settings and counters do not cross the cutover. |
| Inhibition during post-command INFO ([LC-050](../reference/openhidbus-conformance.md#request-lifecycle), [SP-044](../reference/openhidbus-conformance.md#spi)) | Host session and channel owners | Compare matching INFO, valid state 1, and valid state 1 with a post-SPI-reset settings mismatch. Matching INFO allows otherwise eligible work; inhibition blocks bus work but permits an explicitly authorized safe reset on a synchronized channel. The SPI mismatch still bars the channel for the session. |
| Valid execution-fault responses ([Host failure handling](../reference/openhidbus-host.md#handling-failures)) | Host channel owner | Return valid `BUS_TIMEOUT` or `BUS_ERROR`, then vary fresh INFO between eligible and inhibited. Admit no more work until the INFO decision. For `INTERNAL`, retain the result and reliable counts, but a fresh INFO read alone cannot authorize further bus work. |
| First Output after configuration ([US-048, US-057](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)) | Device session owner, with USB backend | Deliver the first OUT immediately after configuration without a preceding Feature read. Process it only after the new Identity, INFO and channel state are installed; do not use old or partially initialized state, even while old hardware cleanup is still pending. |
| Armed IN after channel transport failure ([transport failure rules](../reference/openhidbus-protocol.md#transport-failures)) | Device USB owner and backend | Fail OUT ordering on one channel with its IN frame armed and another channel ready. No unsent frame from the failed channel transmits after restriction, its buffer is retained until release, and the peer channel continues. Compare with a frame already transmitted before restriction. |
| Host revalidation on USB resume ([session-change guidance](../reference/openhidbus-host.md#detecting-a-session-change)) | Host session owner, with backend resume observation | Resume with an END still queued for an admitted request, both with session state preserved and after a reset during suspend. If the resume gate wins the handoff race, hold END until validation succeeds and the original request remains eligible. If END handoff wins, retain its delivery evidence. Keep the Input reader and original deadlines running. Expiry or a session change must prevent the held END from being released. Rediscover and apply old-traffic checks before reuse after a change. |
| Interface-wide Input failure ([TR-007](../reference/openhidbus-conformance.md#transport), [RC-023](../reference/openhidbus-conformance.md#clock-and-recovery)) | Host session owner, with backend error attribution | With two outstanding requests and one committed result, compare an unidentifiable invalid report, an endpoint halt and a malformed report attributable to one channel. The first two fence unsent Output and fail both unresolved requests with INFO attempts; preserve the committed result. Only the halt requires a new session on account of this failure alone. A channel-local failure leaves independently tracked peers usable. |
| Fresh INFO before caller-directed continuation ([RC-011, RC-023](../reference/openhidbus-conformance.md#clock-and-recovery)) | Host session owner | Return ready INFO in the failure diagnostic, then inhibited INFO on fresh admission. Do not send bus work or treat the earlier snapshot as authorization. Also exercise ready fresh INFO with an unsatisfied original post-command check: admission remains blocked. Never automatically replay the failed operation. |
| Diagnostic capacity on a shared failure ([RC-023](../reference/openhidbus-conformance.md#clock-and-recovery)) | Host session owner and backend | With two channels outstanding, inject a shared Input failure and block the first diagnostic read. A backend admitted for both channels must safely start both INFO reads within the diagnostic limit and report both unresolved outcomes as unknown. A backend whose serialized path can strand the second read must not admit both requests. |
| Superseded resume validation ([session-change guidance](../reference/openhidbus-host.md#detecting-a-session-change)) | Host session owner and backend | Hold an END fragment and delay the first resume's ready INFO result across a second suspend and resume. Complete the old read while the current check is pending, and in a separate run complete it last. Only the current check can authorize release; if it finds a session change, do not release the old END. Do not renew response deadlines. |
| SPI settings before external select ([SP-067](../reference/openhidbus-conformance.md#spi)) | Host SPI channel owner and external-select coordinator | Change clock or configuration for an external-select exchange. Block or fail each required control response or INFO check in turn: do not invoke selection preparation, assert or arm select, or send exchange Output. On success, verify settings first, then establish first-edge and selection assurances before submitting the exchange. |
| Adapter-wide reset versus external-select preparation ([host reset safety](../reference/openhidbus-host.md#recovery)) | Host adapter-wide reset owner, SPI channel owner and external-select coordinator | Race each adapter-wide reset kind against selection preparation for an already admitted exchange. If the barrier wins, no callback starts or select arms. If the preparation handoff wins, delay callback entry, then separately delay a trigger after observing select inactive. Do not submit reset without board-specific evidence that covers the deferred effects and remains valid through reset. Preserve earlier outcomes and send no exchange Output while the barrier is in force. |

Current test assignments and recorded results are maintained separately in the
[architecture evidence record](../evidence/architecture-evidence.md).
</details>

## Example lifetime

1. **Open:** Select an adapter, open the shared Backend and validate the
   channel's required INFO before its first Output.
2. **Prepare:** Check operation support and limits before sending the request.
3. **Transfer:** Encode one write-read request. It can span several Output
   reports, but the adapter validates and runs one transaction with a repeated
   START. The response can also span reports.
4. **Resolve:** Return reliable progress and data. If the response is lost,
   completion is unknown. Even a read can consume peripheral data; do not
   replay it automatically.

## Design choices and costs

| Choice | Trade-off |
| --- | --- |
| Channel settings | A shared channel clock avoids redundant changes, but alternating rates costs command round trips. SPI mode and selection remain per exchange. |
| One HID interface | Report IDs identify up to 16 channels per family without interface mapping. Channels share endpoints, and exclusive open cannot isolate one channel. |
| Per-channel INFO and one request | Snapshots expose capabilities and state; one outstanding request per channel simplifies correlation while independent channels can progress. |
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
