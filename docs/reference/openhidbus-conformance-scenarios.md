# Draft OpenHIDBus conformance scenarios

These scenarios describe expected behavior for the
[protocol reference](openhidbus-protocol.md). They are not executable vectors
or evidence that an implementation has passed them. Formal assignments and
conformance vectors require an approved specification revision. The protocol
signature and version must be assigned before exact byte-level release
vectors can be completed. Clock and reset use command `0x21` and `0x22` for
I²C, and `0x41` and `0x42` for SPI, respectively.

Message bytes below exclude the report ID and frame headers. Each example
assumes a valid, operational channel advertising the required capabilities
and limits.

- **I²C write-read:** request
  `01 00 20 00 01 00 02 00 50 00 10` writes `10` to seven-bit address
  `0x50` and requests two read bytes. An OK response returning `aa bb` is
  `01 00 20 00 01 00 02 00 50 00 aa bb`.
- **SPI partial read:** for mode 0, active-low select 0 and half duplex,
  request `02 00 40 00 01 00 02 00 00 10 ff 9f` writes `9f` and then
  requests two bytes using `ff` as fill. If safe timeout cleanup follows
  one reliable read byte `aa`, the response is
  `02 00 40 13 01 00 01 00 00 10 aa`. A later byte after an unreliable
  first byte cannot be returned as the prefix.

| Case | Expected behavior |
| --- | --- |
| A 60-byte message, or a 61-byte message | One frame; or two frames with fragment lengths 60 and 1 |
| Initialized, nonzero unused fragment bytes | Ignore them when reassembling the message |
| Output continuation skips, repeats or reverses a frame index | Discard the partial message and offending frame; wait for START |
| An incomplete Output message waits without another frame or session end | Retain it without an assembly timer; accept a valid next continuation |
| Valid Output START after the first frame of a partial request | Replace the partial request if the new START is within capacity |
| Wrong-length Input report identifying an advertised channel during a partial response | Discard the report and partial response, stop Output on that channel, and report the failure and any unknown completion |
| Wrong-length or unadvertised-ID Input report with no identifiable channel while requests are outstanding | Stop Output on the interface, discard all partial Input messages, and report every unresolved request as completion unknown; later Input does not resolve them |
| Invalid or out-of-order Input frame on an advertised channel | Discard the frame and any partial response, stop Output on that channel, and report the failure and any unknown completion |
| Input START arrives while a partial Input response exists | Discard both messages, stop Output on that channel, and report the outstanding request as completion unknown |
| Complete Input message is shorter than the 10-byte common header | Do not correlate partial fields; stop Output on that channel and report the outstanding outcome as unknown |
| Output arrives while the request is executing or the final response transmission is incomplete | Discard it without response or later execution |
| Output arrives after the host validated the complete response and final response transmission completed | Accept it as the next request |
| Output START arrives during an active bus transaction | Discard it; do not abort the transaction |
| Output ordering fails and a valid error response can be sent | Inhibit the channel, attempt to abort active work, and send the error response |
| Output ordering fails and no valid error response can be sent | Inhibit the channel, attempt to abort active work, and the host may receive no complete response |
| Complete request with a short header or zero `seq` | Discard within `operation_ms` without execution or a response |
| Remembered `seq` and malformed command data | Return `DUPLICATE` before command-specific validation |
| Unknown command and otherwise malformed command data | Return `UNKNOWN_COMMAND` before command-specific validation |
| A non-duplicate request receives a pre-execution rejection, then its `seq` is reused | Remember the rejected request's `seq`; return `DUPLICATE` for the reuse |
| Host receives `DUPLICATE` for its rejected request | Treat that request as not executed; use a different sequence rather than replaying automatically |
| Complete response has the wrong `seq` or `cmd` | Stop Output on that channel and report any outstanding completion as unknown |
| Response arrives when the host has no outstanding request | Treat it as a transport failure and stop Output on that channel |
| Request waits in cross-channel serialization until `operation_ms` expires before command execution | Return `BUS_TIMEOUT` with zero progress if cleanup is unnecessary; do not start the command |
| I²C request has entered execution and waits for bus acquisition until the cutoff before START | Return `BUS_BUSY` with zero progress if safe cleanup is established |
| SPI request has entered execution but times out before attempting select assertion | Return `BUS_TIMEOUT` with zero progress if safe cleanup is established |
| Clock or reset response uses a nonzero request `target` | Echo `target` unchanged in the response |
| Request status field is nonzero | Ignore it for execution; a valid request executes normally |
| `SET_REPORT` to channel INFO | Stall the write without changing the channel or starting bus work |
| INFO `max_message_size` of 13, 14, 1022 or 1023 | Reject 13 and 1023; accept 14 and 1022 only if all other limits are valid |
| SPI `n = 1`, `min_hz = 1000`, `operation_ms = 1` | Reject INFO: one byte needs at least 8 ms of nominal clocking |
| Same SPI settings with `operation_ms = 8` | The nominal inequality passes; actual setup, scheduling and cleanup must also fit |
| I²C bus unavailable until cutoff, before START | Return `BUS_BUSY` with zero counts if cleanup is safe; otherwise return `INTERNAL` |
| I²C `BUS_BUSY` before START followed by counter read | `counter_transactions` does not increment for the unsuccessful transfer |
| I²C clock request is unsupported | Return `UNSUPPORTED`; preserve the previous `clock_hz` |
| I²C receives command `0x21` with a valid clock payload | Process it as the clock command |
| I²C receives command `0x22` with an empty command payload | Process it as the reset command |
| SPI receives command `0x41` with a valid clock payload | Process it as the clock command |
| SPI receives command `0x42` with an empty command payload | Process it as the reset command |
| SPI clock request and OK/error response lengths | Request and OK are 14 message bytes; error is 10 message bytes |
| SPI reset request and response lengths | Request and response are exactly 10 message bytes |
| SPI execution fault with reliable receive prefix | Return the prefix as exactly `read_count` and `write_count` only for confirmed clocks |
| SPI write progress is unknown | Use `0xffff` only for an active write with unknown confirmed progress |
| SPI exchange returns when `read_count < write_count` in full duplex | Retain only requested reliable receive positions; discard later receive samples |
| SPI direction count or `max_exchange` is exceeded | Reject before select assertion with `LIMIT` |
| SPI mode is not advertised | Return `UNSUPPORTED` before select assertion |
| SPI chip-select index is unknown | Return `INVALID` before select assertion |
| SPI select assertion fails before the first 8 clocks | Return no reliable receive bytes and `read_count = 0` |
| SPI reset restores and verifies the clock | Publish state 0, increment `counter_resets` and return OK |
| SPI reset cannot restore or verify the clock | Do not report OK; publish state 1 before the error response |
| SPI clock or reset execution starts and then fails | Increment `counter_controls` regardless of final status or response delivery |
| SPI select/clock cleanup fails after the final byte is reliably sampled | Preserve the received prefix; return timeout, bus error or internal as cleanup requires |
| SPI read-only exchange transmits fill | Do not increment `write_count`; retain only reliable received bytes |
| Host has an SPI operation with unknown completion | Do not probe clock rates or issue a new exchange until the channel boundary is established |
| Host has an I²C operation with unknown completion | Do not probe clock rates or issue a new transfer until the channel boundary is established |
| I²C read of multiple bytes | ACK each byte except the last; NACK the last |
| Seven-bit write address is NACKed | Return `ADDRESS_NACK` with zero write and read counts |
| Ten-bit initial address is NACKed on its second byte | Return `ADDRESS_NACK` with zero write and read counts |
| Standalone ten-bit read header is NACKed after repeated START | Return `ADDRESS_NACK` with zero write and read counts |
| I²C probe address is NACKed | Return `ADDRESS_NACK` with zero write and read counts |
| I²C probe address is ACKed and STOP succeeds | Return `OK` with zero write and read counts |
| Ten-bit write-read rejects the read header after repeated START | Return `ADDRESS_NACK`, full requested write count and zero read count |
| I²C write data byte is NACKed after ACKed bytes | Return `DATA_NACK`, the confirmed write prefix and zero read count |
| I²C arbitration is lost with a confirmed prefix | Return `ARBITRATION_LOST` with confirmed contiguous counts; do not generate STOP, extra clocks or a bus clear |
| Ten-bit I²C write-read | After the repeated START, send only the ten-bit read header, not the low address byte again |
| I²C transfer stretches longer than `stretch_ms` plus tolerance before `operation_ms` | Abort with `BUS_TIMEOUT` when safe cleanup is established |
| INFO with reserved bits set or inconsistent limits | Reject INFO; do not use the channel for bus access |
| Reset after `counter_resets` reaches `0xffffffff` | A successful reset leaves the counter saturated |
| Inhibited channel with unsafe reset attempt | Do not execute reset; remain inhibited |
| Started reset fails | Publish state 1 unless already inhibited, and report the applicable error |
| I²C reset reaches its execution cutoff | Return `BUS_TIMEOUT` if safe cleanup succeeds; otherwise return `INTERNAL` and inhibit |
| Lost response or timeout | Stop sending requests on the channel; preserve unknown completion and do not replay automatically |
| USB suspend while a response is ready | Preserve the session and hold the response until resume, unless the session ends |
| USB suspend while 5 ms remains on `operation_ms` | Suspend time counts toward the deadline; either complete, prepare a safe abort status, or publish inhibition before it |
| Operation deadline expires safely during I²C acquisition before START | Prepare `BUS_BUSY`; preserve it until resume or discard it if the session ends |
| Operation deadline expires safely during SPI select setup or exchange | Prepare `BUS_TIMEOUT`; preserve it until resume or discard it if the session ends |
| Operation deadline expires without established safety | Publish INFO state 1; preserve `INTERNAL` with normal correlation when possible, otherwise keep completion unknown and establish a new USB session |
| Accepted `SET_INTERFACE` selects the already-active alternate setting | End the USB session exactly as for a setting change |
| Accepted `SET_CONFIGURATION` selects the current configuration | End the USB session exactly as for a configuration change |
| `SET_INTERFACE` or `SET_CONFIGURATION` completion is uncertain | Stop using the interface and establish a new USB session before reuse |
| USB reset with an old controller completion pending | Invalidate old work; the late completion must not affect the new session |
| Host and adapter observe a USB reset at different times | Each side starts its new session only after local cleanup and invalidation; no request, response or completion crosses the boundary |
| A response frame remains ready while another channel sends | Send no more than one frame from that other channel before serving the waiting frame |
| A response remains ready, USB is active and unsuspended, the Input endpoint is not halted, no persistent transfer errors occur, and the host reads | Eventually send the waiting frame |
| A response is ready while its channel is inhibited | Do not delay it solely because the channel is inhibited |
| Independent channels executing concurrently | Keep framing, requests and responses separate |
| Shared controller failure inhibits dependent channels | A channel sharing the unsafe controller must not start work; unrelated channels remain independent |
| Host validates response fields in order | Check channel, sequence, command, status applicability, target echo, length, counts and receive prefix |
| Clock or reset target does not match the request echo | Treat an echoed target mismatch as a transport failure |
| Input START or continuation arrives with no outstanding request | Stop Output on that channel immediately; do not retain the unsolicited partial response |
| Host detects an invalid status for a clock or reset command | Treat it as a transport failure; do not treat the invalid family status as a bus result |
| I²C clock response contains `ADDRESS_NACK` or `DATA_NACK` | Reject as invalid status applicability |
| SPI clock or reset response contains a bus-specific I²C status | Reject as invalid status applicability |
| SPI request has both counts zero | Return `INVALID` before select assertion |
| SPI exchange count is nonzero but exceeds a limit | Return `LIMIT` before select assertion |
| Valid `INTERNAL` response to a transfer or clock request | Stop replay and clock probing; a permitted reset may recover the intact stream |
| Post-serialization shared resource becomes unsafe | Return `CONTROLLER_INHIBITED` with zero counts before bus setup |
| `GET_REPORT(Feature)` requests fewer than 64 data bytes | Stall the request |
| Malformed report ID, length or payload is received on a data endpoint | Discard or reject in-band; do not halt the interrupt endpoint |
| SPI mode 0, 1, 2 or 3 | Use the specified idle level and sample edge; one clocked byte has eight complete cycles |
| SPI select/hold or inter-byte timing varies by board | Host does not advertise or require a board-specific byte gap; adapter applies board timing |
| I²C probe after clock budget is accepted | Use seven-bit or ten-bit address-sequence timing in the deadline check |
| I²C stretch at `stretch_ms`, between it and the tolerance bound, then above the bound | Continue or abort within the tolerance window; abort above the upper bound unless the operation cutoff occurs first |
| I²C target holds SDA low after successful reset | Report safe controller cleanup, not guaranteed physical-bus idle |
| Channel reset does not clear I²C or SPI counters | Keep counters modulo `2^32` where applicable; increment them only for confirmed events |
| USB session end clears counters | Clear every counter, sequence history and partial frame; do not carry prepared work across the session |
| `counter_faults` is prepared for a cross-channel timeout or execution fault | Count when the prepared primary response is a fault; do not count pre-execution rejection |
| USB endpoint halt occurs | Stop Output interface-wide, discard partial Input and unresolved outcomes, and require a new transport boundary |
| Control request reads or writes stream data reports | Stall `GET_REPORT(Input)` and `SET_REPORT(Output)` |
| Feature or stream control request changes no bus state | Feature reads are snapshots; writes stall; idle/protocol requests do not alter OHBP state |
| Host write of the next request overlaps final response-frame completion | Discard no valid request merely due to firmware scheduling; host waits for final transmission and validation |
| Repeated suspend occurs during an operation | Suspend time continues to consume `operation_ms`; resume does not reset or extend the deadline |
| Suspend interrupts cross-channel serialization | Prepare `BUS_TIMEOUT` with no progress if cleanup succeeds |
| Suspend interrupts I²C acquisition before START | Prepare `BUS_BUSY` with no progress if cleanup succeeds |
| Suspend interrupts I²C transfer after START | Prepare `BUS_TIMEOUT` if safe cleanup succeeds |
| Suspend interrupts SPI select setup or exchange | Prepare `BUS_TIMEOUT` if safe cleanup succeeds |
| Device Identity signature or version is unsupported | Reject discovery and do not read or use channel INFO |
| Descriptor channel count differs from Identity channel count | Reject the candidate interface before bus access |
| Identity firmware name or serial number differs across candidates | Do not infer protocol compatibility; use signature, version and capabilities |
| Sequence wrap is reached while stale traffic could remain | Do not reuse the sequence or channel until stale traffic is excluded |
| Host cannot prove whether failed Output delivery reached the adapter | Preserve completion unknown and do not replay automatically |
