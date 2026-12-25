# Draft OpenHIDBus conformance scenarios

These scenarios describe expected behavior for the
[protocol reference](openhidbus-protocol.md). They are not executable vectors
or evidence that an implementation has passed them. Formal assignments and
conformance vectors require an approved specification revision.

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
| Missing, repeated or out-of-order continuation | Discard the partial message and offending frame; wait for START |
| Earlier Output is buffered when a recovery START arrives | Process received frames in USB receipt order; do not let START overtake earlier Output |
| Old Input frame already in flight at supersession | Settle it before sending the replacement response START |
| Short common header or zero `seq` | Discard without a response or execution |
| Remembered `seq` and malformed command data | Return `DUPLICATE` before command-specific validation |
| Unknown command and otherwise malformed command data | Return `UNKNOWN_COMMAND` before command-specific validation |
| `SET_REPORT` to channel INFO | Stall the write without changing the channel or starting bus work |
| INFO `max_message_size` of 13, 14, 1022 or 1023 | Reject 13 and 1023; accept 14 and 1022 only if all other limits are valid |
| SPI `n = 1`, `min_hz = 1000`, `operation_ms = 1` | Reject INFO: one byte needs at least 8 ms of nominal clocking |
| Same SPI settings with `operation_ms = 8` | The nominal inequality passes; actual setup, scheduling and cleanup must also fit |
| I²C bus unavailable until cutoff, before START | Return `BUS_BUSY` with zero counts if cleanup is safe; otherwise return `INTERNAL` |
| I²C read of multiple bytes | ACK each byte except the last; NACK the last |
| Ten-bit I²C write-read | After the repeated START, send only the ten-bit read header, not the low address byte again |
| INFO with reserved bits set or inconsistent limits | Reject INFO; do not use the channel for bus access |
| Reset after `counter_resets` reaches `0xffffffff` | A successful reset leaves the counter saturated |
| Inhibited channel with unsafe reset attempt | Do not execute reset; remain inhibited |
| Started reset fails | Leave resetting state, publish inhibition and report the applicable error |
| Lost response or timeout | Preserve unknown completion; do not replay automatically |
| USB suspend while a response is ready | Preserve the session and hold the response until resume, unless the session ends |
| USB reset with an old controller completion pending | Invalidate old work; the late completion must not affect the new session |
| A response frame remains eligible while another channel sends | Send no more than one frame from that other channel before serving the waiting frame |
| Independent channels executing concurrently | Keep framing, responses and recovery state separate |
