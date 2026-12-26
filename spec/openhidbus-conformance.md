# Historical OHBP conformance coverage

> This document describes the pre-v1 design and is not normative for released
> OHBP v1. The current v1 validation plan is under `docs/reference/`.

This historical document defined how conformance vectors were named
and which report-visible behaviour of the
[OpenHIDBus Protocol (OHBP) specification](../docs/reference/openhidbus-protocol.md) they
must cover. Host decisions are covered by the `HOST-` groups in the
[host reference](openhidbus-host.md#part-2-host-conformance) and
electrical behaviour by the `DEV-` groups in the
[device reference](openhidbus-device.md#device-conformance).

## Vector rules

Every normative row below, and every row of the
[host conformance](openhidbus-host.md#part-2-host-conformance) and
[device conformance](openhidbus-device.md#device-conformance) tables,
MUST have at least one conformance vector, named with the given prefix
and a sequence number, for example `I2C-PROC-05-01`. A rule without a
vector is not ready for a frozen minor. Each vector states the expected
status, progress counts, `reset_epoch` and `controller_state`, effects
on sibling channels and, for electrical rules, the expected bus edges.

Vectors run against fakes of the device and HID backend; hardware runs
are separate evidence and never substitute for them.

## Report-visible groups

| Prefix | Rule source | Minimum coverage |
| --- | --- | --- |
| `ID` | [Device Identity](../docs/reference/openhidbus-protocol.md) | Layout, version and channel-count fields of a valid report, including 16 channels of each family with the last report IDs `0x3E`/`0x3F` and `0x5E`/`0x5F`; GET_REPORT parameters |
| `VER` | [Protocol versions](../docs/reference/openhidbus-protocol.md) | Accepted `0.1`; rejected `0.0` and other `0.minor` |
| `I2C-INFO` | [I²C INFO](../docs/reference/openhidbus-protocol.md) constraints, including 32-bit `reset_epoch`, `report_size`, `clock_hz` above 1000000 and every current reserved range | One valid snapshot; one rejection per constraint and a descriptor/INFO report-size mismatch; an otherwise valid current clock with an advertised `std_clocks` rate that cannot meet the execution budget is rejected |
| `I2C-CLK` | [I²C configuration](../docs/reference/openhidbus-protocol.md) | Accepted rate; each rejection reason |
| `I2C-PROC-nn` | [I²C request processing](../docs/reference/openhidbus-protocol.md) step `nn` | Each step's outcome, including the step-1 discards, and BUS_BUSY at step 11 with no START |
| `I2C-BUS` | [Bus errors](openhidbus-device.md#bus-errors) and [progress counts](../docs/reference/openhidbus-protocol.md) | Each bus-error row's status and progress counts as seen in the response |
| `SPI-INFO` | [SPI INFO](../docs/reference/openhidbus-protocol.md) constraints, including 32-bit `reset_epoch`, `report_size`, `min_hz` and `max_hz` as committable bounds and every current reserved range | One valid snapshot; one rejection per constraint and a descriptor/INFO report-size mismatch |
| `SPI-CLK` | [SPI configuration](../docs/reference/openhidbus-protocol.md) | Committed `clock_hz` for ceilings between divider steps, at `min_hz`, above `max_hz` (commits `max_hz`) and above 65.535 MHz; zero and ceilings below `min_hz` rejected |
| `SPI-PROC-nn` | [SPI request processing](../docs/reference/openhidbus-protocol.md) step `nn` | Each step's outcome, including at step 6 a nonzero byte after the fill byte returning MALFORMED with RX set, with TX and RX both clear and with `count` zero; at step 7 TX and RX both clear and a read-only `count` zero, each with valid padding; and a read-only `count` above `max_exchange` passing step 6 and returning LIMIT at step 9 |
| `I2C-OP` | [I²C operations](../docs/reference/openhidbus-protocol.md) | All advertised combinations of seven/ten-bit addressing and write, read, write-read and probe; one-byte and advertised maxima |
| `SPI-OP` | [SPI exchange](../docs/reference/openhidbus-protocol.md) | Every advertised mode, MSB/LSB, active-low/active-high select, one-byte and `max_exchange` in each of write-only, read-only and full duplex, a write-only OK response with an empty body, a read-only fill byte of `00` and `ff`, and consecutive exchanges switching between CPOL 0 and 1 returning the expected data; the SCK idle level is checked electrically by `DEV-SPI-MODE` in the [device reference](openhidbus-device.md#device-conformance) |
| `RST` | [Channel reset](../docs/reference/openhidbus-protocol.md) | Request encoding and stalls, including `reset` 2; acceptance in every state; state 2 then one non-wrapping epoch increment, including `255` to `256`; a stall at `0xffffffff`; a joining reset never restarting or extending cleanup; publication through step 7 within `operation_ms` while an old Input report is still queued, and that report delivered with its old `id` and `epoch`; the OUT FIFO drained and marked before step 7, queued or buffered Output discarded at reset acceptance, and a transfer in progress discarded at its end, even after completion; a started old report is not interleaved, and its late completion cannot release a newer response |
| `STATE` | [Per-channel state machine](../docs/reference/openhidbus-protocol.md), [controller state](../docs/reference/openhidbus-protocol.md) | A request whose transfer began while the previous response was awaiting delivery accepted if that delivery was recorded before the transfer ended; reports arriving while validating, executing and awaiting delivery discarded without any Input report or ID-history change; a new request accepted immediately after delivery, including when the stack reports its OUT transfer before the previous IN completion; inhibition published before INTERNAL, persisting until reset or initialization re-evaluates it, initialization that cannot re-establish safe resume enumerating with state 1, and never cleared otherwise |
| `RES` | [Results](../docs/reference/openhidbus-protocol.md) | Zero counts and empty body for every pre-execution status, including STALE_EPOCH, and INTERNAL; progress for `0x10..0x14` self-consistent with request counts and phase ordering, including 0xffff, first and repeated-START ADDRESS_NACK, DATA_NACK and unused-direction counts; no I²C-only status on SPI |
| `CHAN` | [Independent channels](../docs/reference/openhidbus-protocol.md) | Busy, error, inhibition and reset on one channel while another executes concurrently; once a channel is ready, no other channel is selected more than once before it, and an already-started report completes before another selection |
| `DISC` | [Discovery rules](../docs/reference/openhidbus-protocol.md) | Capabilities byte-identical before and after a channel reset and across clock writes; only live fields change |
| `DIAG` | [Channel diagnostics](../docs/reference/openhidbus-protocol.md) | All counters zero after initialization and USB reset; on a fake that counts every event: `transactions` once per executed request, including an address probe and a transfer aborted by a reset, and not for a rejection or discard; `faults` for each executed `0x12..0x15` result, never above `transactions`, and not for NACK or a reset abort; on every device: no counter exceeding the events that occurred, and counting never delaying or changing a response or reset; a counter wrapping from `ffffffff`; counters unchanged by channel resets, clock writes and reads |
| `FW` | [Channel Feature writes](../docs/reference/openhidbus-protocol.md) | Stall for both fields set, another nonzero byte or an undefined `reset` value; clock-write stall while executing, awaiting delivery, inhibited or resetting; atomic commit with no bus traffic or select edge; a timed-out write still queued in the host cannot be fenced by INFO or an unfenced reset; no asynchronous commit after a later ordered control request |
| `TID` | [Transaction IDs](../docs/reference/openhidbus-protocol.md) | `seq` zero discarded, including numeric `id` `0x0100`; first sequence 1 and next sequence 1 after current sequence 255; five-byte little-endian encoding; STALE_EPOCH with no bus activity for an `epoch` other than 32-bit `reset_epoch`, checked after the busy discard and before DUPLICATE; last current-epoch ID recorded when the response is armed, so a retransmission after delivery returns DUPLICATE; retained after OK and each current-epoch family or execution error but not replaced by STALE_EPOCH or DUPLICATE; DUPLICATE with a different payload; history cleared by a channel reset, after which the old `id` returns STALE_EPOCH and the same `seq` with the new epoch is accepted, and by a USB reset |
| `DL` | [Deadlines](../docs/reference/openhidbus-protocol.md) | Result ready within `operation_ms` of Output report receipt for a maximum transfer under concurrent load; an incomplete transfer aborted at the cutoff with BUS_TIMEOUT, or INTERNAL with state 1 when cleanup is unsafe; I²C BUS_BUSY without START when acquisition cannot complete before the cutoff |
| `USBR` | [USB reset and disconnect](../docs/reference/openhidbus-protocol.md) | On a USB reset, and on `SET_CONFIGURATION` to the current value, during a transfer: STOP or select deassertion observed on the bus without waiting for enumeration; pending request, response and ID history invalidated; no late completion or old Input report in the new session; `reset_epoch` 0, counters 0 and a supported clock selected; a channel whose cleanup failed enumerates with state 1 |
| `USBR-DET` | [USB reset and disconnect](../docs/reference/openhidbus-protocol.md) | Self-powered: cable removed during a transfer, with VBUS sensing the reset behaviour on detection, without it the suspend behaviour; after reattachment no Input report from before the detach. Bus-powered: after power is restored, initialization as for `USBR` |
| `WIRE` | Every section illustrated by the [wire examples](../docs/wire-examples.md) | Each byte sequence in the wire examples exists as a vector with the same bytes and expected outcome; changing an example without its vector, or a vector without its example, is a defect |
| `HID` | [USB HID binding](../docs/reference/openhidbus-protocol.md) | Both report-ID prefix conventions; control-endpoint stall paths, including every non-Feature report type and `SET_REPORT(Input)`, and Feature report-ID byte checks; Feature `wLength` above 64 (64 bytes then a zero-length packet), at 64 (no zero-length packet) and below 64 (stall); descriptor/INFO mismatch and every size-rule violation rejected before any bus operation, including 64 beside a larger report and 1023 alone; Feature requests answered or stalled while all channels execute, reset or hold unread Input; `SET_IDLE`, `GET_IDLE` and `SET_PROTOCOL` stalled or accepted without changing OHBP state; `SET_INTERFACE` stalled or ending the session; suspend and resume preserving a held response |
| `FRAME` | [Report framing](../docs/reference/openhidbus-protocol.md) | On 64-byte-only and mixed 63/271/1023-byte interfaces: each Output discard row, followed immediately by an accepted request; zero bytes after the report up to `L` accepted and padding to 64 or another multiple of 64 rejected when `L > 64`; an empty packet ignored outside a transfer and ending one inside it; no evaluation before the terminating short packet; an unfinished 271-byte transfer followed by reset and flush, then an accepted request; the same transfer joined by a report of matching length executing nothing after the reset; a flush alone causing no response; no effect from elapsed time or suspend; `CLEAR_FEATURE(ENDPOINT_HALT)` dropping an unfinished Output and never restoring a pre-reset or stale Input; Input reports of every size ending without padding, a zero-length packet or interleaving |

### OHBP 0.2 recovery and correlation vectors

These scenarios are for the 0.2 fixed-frame profile. Each starts with
fresh channel state and uses a controllable host and device fake. Unless
otherwise stated, the channel starts at epoch 2 and state 0; its epoch and
state and any sibling channels remain unchanged. A successful reset in a
scenario advances the affected channel to epoch 3 and state 0.

| Vector | Input and initial state | Expected observation |
| --- | --- | --- |
| `RES-ARB-01` | I²C write of 8 bytes; arbitration is lost after 3 ACKed payload bytes | `ARBITRATION_LOST`, `write_count` 3, `read_count` 0, empty body; release lines without STOP |
| `RES-ARB-02` | I²C write-read of 4 and 2 bytes; write completes, then arbitration is lost while releasing the final read NACK | `ARBITRATION_LOST`, `write_count` 4, `read_count` 2, empty body; no STOP |
| `RES-ARB-03` | I²C write of 8 bytes; arbitration is lost with unreportable write progress | `ARBITRATION_LOST`, `write_count` `0xffff`, `read_count` 0, empty body; no STOP |
| `FRAME-CLEAR-01` | Two channels in Respond: one response has sent a non-final frame, the other has not started. Clear IN before either final completion is recorded | Both undelivered responses are invalidated; no pre-clear frame is retransmitted after the endpoint clear; no later frame of either response is sent; a channel reset clears each channel before reuse |
| `FRAME-CLEAR-02` | Record channel A's final-frame completion before IN clear; channel B remains in Respond. Deliver a delayed completion for B after reset and a new response is armed | A remains delivered; B is invalidated. B's late completion cannot release or replace its new response; sibling work remains serviceable |
| `FRAME-CLEAR-03` | The host validates channel A's final response but the device has not recorded its ACK; another channel causes an IN clear | The validated result remains valid. Before reusing A or any other channel, the host applies normal completion-unknown recovery and does not replay the request |
| `FRAME-CLEAR-04` | An automatic IN clear occurs while channels are in use | Unresolved responses are invalidated. The host resumes at a known report boundary and resets only channels whose completion is uncertain before reuse |
| `FRAME-CLEAR-05` | An automatic IN clear has an uncertain outcome; attempt later Input or Output | Stop new work, establish or confirm the endpoint/report state, and reset unresolved channels. If confirmation fails, reuse requires a confirmed new USB session |
| `FRAME-CLEAR-06` | A channel clock write was submitted before a successful IN clear and has not settled | Settle the earlier write before recovery reset; do not allow a new clock write or data request until the reset completes |
| `FRAME-OUT-CLEAR-01` | An automatic OUT clear occurs with a partially sent request on A and an unresolved response on B | Partial and incomplete Output is discarded. A and B are treated as completion unknown and reset before reuse; C remains usable |
| `FRAME-OUT-CLEAR-02` | An OUT clear has an uncertain outcome with a request unresolved | Stop new work, report unknown completion, and do not replay. Reuse requires confirmed endpoint state or, if confirmation fails, a confirmed new USB session |
| `RST-OUTPUT-01` | An earlier host Output for a channel remains queued when reset is requested | The host stops new Output and settles the queued write before submitting reset. If it cannot settle the write, it keeps the channel out of use |
| `TID-DUP-01` | A known successful request A at epoch 2, `seq` 5 is followed by different request B using the same ID | B gets DUPLICATE and does not execute. A's retained result is not returned as B's result; no automatic retry occurs. The next genuinely new request may use `seq` 6 |
| `TID-DUP-02` | A duplicate is rejected but the earlier result is unavailable or indicates INTERNAL | Report the duplicate submission as not executed and the earlier outcome as unknown; reset before another request, using the confirmed new epoch and `seq` 1 |
| `HOST-OWN-01` | After confirming epoch 2, wait for an I²C read of 1 byte. Deliver a well-framed epoch-1 response with 8 read bytes, then the valid epoch-2 response | Discard the old response without comparing its count or body with the current request; do not reset or invalidate the current request, and accept its matching response |
| `HOST-OWN-02` | Wait for a current-epoch response; deliver a well-framed message too short to contain its five-byte `id` | Treat it as invalid, retain unknown completion, and reset before reuse |
| `HOST-OWN-03` | Wait for a current-epoch response; deliver a frame for that channel containing an old `id` but invalid nonzero frame padding | Reject the invalid frame before using its `id`; retain unknown completion and reset before reuse |
| `HOST-OWN-04` | Wait for `seq` 5 at epoch 2; deliver a well-framed message with `seq` 4 at epoch 2, then the matching response | Discard the mismatched message, report a possible ownership or device fault, continue waiting and accept the matching response |
| `HOST-RESP-01` | An outstanding request at epoch 2, `seq` 5 receives a matching INTERNAL response | Record unknown completion and inhibition; never replay. Reset before another request, and use the confirmed new epoch with `seq` 1 |

## Freeze gate

Before a minor is frozen:

* the conformance corpus MUST identify the exact wire major and minor it
  represents and cover every normative row in the protocol and companion
  references;
* the corpus MUST pass against at least two independently authored
  implementations, or against one implementation and a separately
  reviewed fake;
* no wire layout may depend on unverified host or bus behaviour;
* the release record MUST list fake-vector, hardware, operating-system
  and controller evidence separately, and MUST NOT report anything
  untested as passing.

### Windows HIDClass gate

This gate applies to 0.1. It uses one adapter with 63-, 271- and 1023-byte
channels, and separately an adapter with only 64-byte reports. Every case
MUST be observed on both where it applies.

| Case | Required observation |
| --- | --- |
| Send a request on the smallest channel | Exactly one operation on that channel |
| Send a 271-byte report | Exactly one operation with the original payload |
| Send a 63-byte channel as 64 bytes, or send 271 bytes padded to 320 bytes | Rejected locally by the host/backend evidence; no 64-byte or 320-byte transfer ends as a new report |
| Receive a response on the smallest and on the 1023-byte channel | Complete, and identified by report ID and descriptor `R_i` |
| Alternate responses between channels of different sizes | No corruption, merging or misrouting |
| Reset during a large Output and during a large Input | No stale response accepted; no old bytes executed |
| Cancel a multi-packet Output, then recover and use a sibling channel | No bytes joined into a request; the sibling request executes once |
| End the host process during a multi-packet Output, then open the adapter again | The new owner's first request executes once |

Record the Windows release, HID API and backend versions, descriptor,
`HidP_GetCaps` lengths, and the `ReadFile` and `WriteFile` buffer and
completion lengths. Record the USB transfer lengths separately: an API
buffer length does not show what was sent. Software captures such as
USBPcap may not show individual packets, so use a hardware analyser where
packet evidence is needed. The result applies only to the recorded setup.
