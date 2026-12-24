# OHBP conformance coverage

This document is normative. It defines how conformance vectors are named
and which report-visible behaviour of the
[OpenHIDBus Protocol (OHBP) specification](openhidbus-protocol.md) they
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
| `ID` | [Device Identity](openhidbus-protocol.md#device-identity-report-0x01) | Layout, version and channel-count fields of a valid report, including 16 channels of each family with the last report IDs `0x3E`/`0x3F` and `0x5E`/`0x5F`; GET_REPORT parameters |
| `VER` | [Protocol versions](openhidbus-protocol.md#protocol-versions) | Accepted `0.1`; rejected `0.0` and other `0.minor` |
| `I2C-INFO` | [I²C INFO](openhidbus-protocol.md#i²c-info-capabilities) constraints, including `clock_hz` above 1000000 and reserved bytes 8..9 and 20..23 | One valid snapshot; one rejection per constraint |
| `I2C-CLK` | [I²C configuration](openhidbus-protocol.md#i²c-channel-configuration) | Accepted rate; each rejection reason |
| `I2C-PROC-nn` | [I²C request processing](openhidbus-protocol.md#i²c-request-processing) step `nn` | Each step's outcome, including the step-1 discards, and BUS_BUSY at step 11 with no START |
| `I2C-BUS` | [Bus errors](openhidbus-device.md#bus-errors) and [progress counts](openhidbus-protocol.md#progress-counts) | Each bus-error row's status and progress counts as seen in the response |
| `SPI-INFO` | [SPI INFO](openhidbus-protocol.md#spi-info-capabilities) constraints, including `min_hz` and `max_hz` as committable bounds and reserved bytes 8..9 | One valid snapshot; one rejection per constraint |
| `SPI-CLK` | [SPI configuration](openhidbus-protocol.md#spi-channel-configuration) | Committed `clock_hz` for ceilings between divider steps, at `min_hz`, above `max_hz` (commits `max_hz`) and above 65.535 MHz; zero and ceilings below `min_hz` rejected |
| `SPI-PROC-nn` | [SPI request processing](openhidbus-protocol.md#spi-request-processing) step `nn` | Each step's outcome, including at step 6 a nonzero byte after the fill byte returning MALFORMED with RX set, with TX and RX both clear and with `count` zero; at step 7 TX and RX both clear and a read-only `count` zero, each with valid padding; and a read-only `count` above `max_exchange` passing step 6 and returning LIMIT at step 9 |
| `I2C-OP` | [I²C operations](openhidbus-protocol.md#operations) | All advertised combinations of seven/ten-bit addressing and write, read, write-read and probe; one-byte and advertised maxima |
| `SPI-OP` | [SPI exchange](openhidbus-protocol.md#spi_exchange-0x40) | Every advertised mode, MSB/LSB, active-low/active-high select, one-byte and `max_exchange` in each of write-only, read-only and full duplex, a write-only OK response with an empty body, a read-only fill byte of `00` and `ff`, and consecutive exchanges switching between CPOL 0 and 1 returning the expected data; the SCK idle level is checked electrically by `DEV-SPI-MODE` in the [device reference](openhidbus-device.md#device-conformance) |
| `RST` | [Channel reset](openhidbus-protocol.md#channel-reset) | Request encoding and stalls, including `reset` 2; acceptance in every state; state 2 then one epoch increment, including `255` to `0`; a joining reset never restarting or extending cleanup; publication within `operation_ms` while an old Input report is still queued, and that report delivered with its old `id` and `epoch` |
| `STATE` | [Per-channel state machine](openhidbus-protocol.md#per-channel-state-machine), [controller state](openhidbus-protocol.md#controller-state) | Reports arriving while validating, executing and awaiting delivery discarded without any Input report and without affecting the active request or ID history, including one with the active request's `id`; a new request accepted immediately after delivery, including when the stack reports its OUT transfer before the previous IN completion; inhibition published before INTERNAL, persisting until a channel reset or device initialization re-evaluates it, initialization that cannot re-establish safe resume enumerating with state 1, and never cleared otherwise |
| `RES` | [Results](openhidbus-protocol.md#results) | Zero counts and empty body for every pre-execution status, including STALE_EPOCH, and INTERNAL; progress for `0x10..0x14`; no I²C-only status on SPI |
| `CHAN` | [Independent channels](openhidbus-protocol.md#independent-channels) | Busy, error, inhibition and reset on one channel while another executes concurrently |
| `DISC` | [Discovery rules](openhidbus-protocol.md#discovery-rules-for-both-families) | Capabilities byte-identical before and after a channel reset and across clock writes; only live fields change |
| `DIAG` | [Channel diagnostics](openhidbus-protocol.md#channel-diagnostics) | All counters zero after initialization and USB reset; on a fake that counts every event: `transactions` once per executed request, including an address probe and a transfer aborted by a reset, and not for a rejection or discard; `faults` for each executed `0x12..0x15` result, never above `transactions`, and not for NACK or a reset abort; on every device: no counter exceeding the events that occurred, and counting never delaying or changing a response or reset; a counter wrapping from `ffffffff`; counters unchanged by channel resets, clock writes and reads |
| `FW` | [Channel Feature writes](openhidbus-protocol.md#channel-feature-writes) | Stall for both fields set, another nonzero byte or an undefined `reset` value; clock-write stall while executing, awaiting delivery, inhibited or resetting; atomic commit with no bus traffic or select edge |
| `TID` | [Transaction IDs](openhidbus-protocol.md#transaction-ids) | `seq` zero discarded, including `id` `0x0100`; STALE_EPOCH with no bus activity for an `epoch` other than `reset_epoch`, checked after the busy discard and before DUPLICATE; last ID recorded when the response is armed, so a retransmission after delivery returns DUPLICATE; retained after OK and after each error status; DUPLICATE with a different payload; history cleared by a channel reset, after which the old `id` returns STALE_EPOCH and the same `seq` with the new epoch is accepted, and by a USB reset |
| `DL` | [Deadlines](openhidbus-protocol.md#deadlines) | Result ready within `operation_ms` of Output report receipt for a maximum transfer under concurrent load; an incomplete transfer aborted at the cutoff with BUS_TIMEOUT, or INTERNAL with state 1 when cleanup is unsafe; I²C BUS_BUSY without START when acquisition cannot complete before the cutoff |
| `USBR` | [USB reset and disconnect](openhidbus-protocol.md#usb-reset-and-disconnect) | On a USB reset, and on `SET_CONFIGURATION` to the current value, during a transfer: STOP or select deassertion observed on the bus without waiting for enumeration; pending request, response and ID history invalidated; no late completion or old Input report in the new session; `reset_epoch` 0, counters 0 and a supported clock selected; a channel whose cleanup failed enumerates with state 1 |
| `USBR-DET` | [USB reset and disconnect](openhidbus-protocol.md#usb-reset-and-disconnect) | Self-powered: cable removed during a transfer, with VBUS sensing the reset behaviour on detection, without it the suspend behaviour; after reattachment no Input report from before the detach. Bus-powered: after power is restored, initialization as for `USBR` |
| `WIRE` | Every section illustrated by the [wire examples](../docs/wire-examples.md) | Each byte sequence in the wire examples exists as a vector with the same bytes and expected outcome; changing an example without its vector, or a vector without its example, is a defect |
| `HID` | [USB HID binding](openhidbus-protocol.md#usb-hid-binding) | Report length discards, both report-ID prefix conventions, control-endpoint stall paths, Feature report-ID byte checks, Feature `wLength` above 64 (64 bytes then a zero-length packet), at 64 (no zero-length packet) and below 64 (stall), Feature requests for undeclared and data report IDs, each data report one interrupt transfer of `R` bytes, in one packet or several when `R` exceeds `wMaxPacketSize`; no execution before the complete Output report has arrived; an Output transfer shorter or longer than `R` discarded without affecting the next report, and every Feature request answered or stalled without waiting for any channel while all channels execute, reset or hold unread Input. Feature latency against the USB 2.0 §9.2.6.4 limits is recorded as advisory, not pass/fail; Output reports with ID `0x01`, a Feature ID, an unadvertised channel's data ID or an unallocated ID discarded with no Input report and no state change on any channel; `SET_IDLE`, `GET_IDLE` and `SET_PROTOCOL` stalled or accepted without changing OHBP state; suspend and resume during execution preserving the held response |
