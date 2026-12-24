# OHBP conformance plan

[Seed vectors](ohbp-development.json) follow this [format](../../schemas/README.md).
Run `python3 -m unittest discover -s tests/conformance -p 'test_i2c.py'`
from the repository root. These standard-library checks exercise I²C
Feature vectors, channel-reset writes, controller transitions, reset
recovery and timed acquisition traces, not a host backend or real firmware.
Exchange and INFO vectors predate the flat I²C data report and the
single-clock INFO layout; they are pending update and do not demonstrate
conformance to the current specification. All language implementations
must pass the same golden corpus for the roles they implement. Independently
review expected bytes; do not regenerate expectations from the codec under test.

Fixture adapter: one OHBP HID interface. The Device Identity report (Feature `0x01`)
reports a zero device identifier, firmware 1.2.3, two I²C and two SPI
channels: report IDs `0x10` (`i2c`), `0x11` (`i2c1`), `0x30` (`spi`) and
`0x31` (`spi1`). It is a read-only 64-byte Feature report,
without a channel transaction or fragment deadlines.
`i2c` and `spi` have channel ID 0
within their respective families. The I²C
interface supports seven-bit addressing, combined write-read and 100000 Hz
only, initialized at 100 kHz with a 32-byte buffer. The SPI interface supports mode 0, MSB first, active-low
select 0 and speed index 0 (1000000 Hz). All applicable data maxima are
32 bytes. Both interfaces use a 500 ms fragment gap and 1000 ms execution
bound. Two additional channels use ID 1 in their respective families:
`i2c1` adds ten-bit addressing, explicit probes and 400000 Hz to `i2c`.
It starts at 400 kHz with a 258-byte buffer but retains 32-byte transfer
limits. `spi1` adds a second speed
(2000000 Hz), modes 1..3, LSB first and active-high select 1 to `spi`.
No other speeds or features. Default output and input report sizes
are both 64 bytes, including report IDs. Both I²C buses have an explicit
single-master policy unless a scenario specifies otherwise. The
`i2c-inhibited-request` exchange starts with `i2c-info-inhibited`
(failed initialization), not the operational default.

Two cases use separate synthetic adapters, not additional channels on the
fixture above: `adapter_spi_only` has one SPI channel and no I²C channels;
`adapter_max` has sixteen I²C (`0x10..0x1F`) and sixteen SPI
(`0x30..0x3F`) channels. Both use the same zero device identifier and
firmware as the main fixture.

## Full hardware-free suite (planned)

Run codecs against exact bytes in both directions, then feed the same
exchanges through a fake HID link, virtual clock and recording bus. Compare
responses, ordered operations and absence of unintended calls. Negative
requests are decoder inputs, not requests a normal host should generate.

| Area | Required cases |
| --- | --- |
| Discovery and evolution | Feature report ID, magic, version, 64-byte length and zero padding, channel counts, I²C INFO report-ID copy, INFO lengths, rates, polarity padding, unsupported versions and commands |
| Encoding | Every command, endian-sensitive values, minimum, maximum and one past maximum |
| Invalid input | Short headers, inconsistent counts, trailing bytes, reserved bits, overflow, invalid statuses and no dispatch |
| Correlation | Zero, wrap, duplicate and mismatched IDs, stale replies, channel reset and contention |
| Framing | Exact fit, one byte over, short final slice, padding, asymmetric sizes, gaps, reordering and repeated fragments |
| Multi-channel concurrency | Interleaved reports of different report IDs, same transaction ID on separate channels, independent deadlines and overlapping I²C/SPI bus-active intervals |
| I²C | Address modes, repeated START without STOP, final NACK, address/data NACK, arbitration loss and stuck bus |
| SPI | All modes, orders and polarities, byte pairing, single select interval and cleanup on abort |
| Recovery | Partial counts, unknown progress, deadline edges, disconnect after execution, no implicit retry |

Include invalid responses and verify that hosts never expose partial data
as success. Add deterministic state-machine tests before relying on random
input generation. The fake device must keep one state machine per channel
and prove independent controllers can execute concurrently. Record the
repository revision and vector names in failures.

## Required sequencing checks

Use the named vectors as inputs to these additional scenarios, not as
independent runs. Start each row with fresh state and a virtual clock.

| Stimulus | Expected observation |
| --- | --- |
| Acquire a channel after a process crash or with no evidence of clean release | No clock write or command before `i2c-reset` completes and a new validated Feature snapshot shows state 0; fail closed if old I/O cannot be fenced |
| Stall or time out `i2c-reset`, then write it again | Repeating is safe; one completed reset and a fresh snapshot are required before resuming; no automatic transfer retry |
| Complete `i2c-write` with ID 5, then a new owner resets the channel and submits a new write using ID 5 | Reset cleared ID history: the write executes once, no DUPLICATE. On `spi`, the same handoff with `spi-two-bytes` yields DUPLICATE with no bus call; the new owner may submit once with ID 3 |
| Repeat the SPI handoff collision but lose or corrupt the duplicate response | Completion is uncertain; quarantine and use coordinated reset or disconnect, never automatically resend the exchange |
| Receive DUPLICATE again for the fresh-ID submission | Fail explicitly and quarantine rather than resubmitting repeatedly |
| Deliver an old driver callback after a channel reset and readback | No stale report, cache change or extra bus call |
| Send the first Output of `combined-register-read`; wait 499 ms and send the second | One combined call; normal result |
| Repeat with a 500 ms gap | FRAGMENT_TIMEOUT for `0x1234`; late continuation discarded; no bus call |
| Repeat the first Output instead of the continuation | MALFORMED for the original request; no bus call |
| Submit `i2c-write` twice with ID 5, consuming the first result | One write; second result DUPLICATE, empty body |
| Hold that write in Execute, then hold its response unread at the USB endpoint; meanwhile send another I²C 0 request and an SPI 0 request | The extra I²C 0 Output is discarded without reply or ID record; original reply preserved; the shared OUT endpoint keeps accepting reports and SPI 0 progresses |
| Start `combined-register-read` and `spi-two-bytes` using ID `0x1234` on both; hold I²C in stretch while SPI completes | Separate replies; no duplicate; SPI clocks before I²C resumes |
| Lose the `i2c-write` reply; cancel and join pending Output, write `i2c-reset`, discard earlier Input, then reread Feature `0x10` | Original outcome unknown; no replay; no Input for ID 5 after the reset; only I²C 0 isolated until a fresh state-0 snapshot; next command uses ID 6 |
| Read `i2c1-info`, run `i2c1-set-clock`, then read `i2c1-info-after-set` | Only bytes 14–15 change from `90 01` to `64 00`; next transfer uses 100 kHz; sibling channels unchanged |
| Overlap the Feature read with that SET and deliver the older read late | Snapshot is entirely old or new, never `90 00` or `64 01`; late completion cannot overwrite the verified new clock |
| Start fresh and submit `i2c-capacity-write` | MALFORMED, clock remains 400 kHz and capacity 258; no bus activity |
| Lose the `i2c1-set-clock` response after commit, reset the channel and read back; then reset USB | Channel reset preserves 100 kHz, no automatic replay; USB reset restores the fixture's 400 kHz initialization |
| Race two callers needing different clocks on one channel | Each SET and dependent transfer holds the owner lock as a unit; no clock change mid-transaction |
| Supply zero, duplicate or decreasing I²C rates, a snapshot clock absent from the list, an old four-byte reply or a mismatched SET echo | Host rejects before bus access |
| Advertise 16 increasing I²C rates then change count to 17 | Full table accepted; overflow into extension area rejected |
| Advertise combined 258/256 bytes at 10 kHz and 100 ms | Reject impossible budget: 4644 clocks cannot fit into 1000 clock periods |
| Controller reports a NACK without phase or write progress | BUS_ERROR, unknown sent count and zero received on a write; no retry |
| After unsafe cleanup, validly submit `i2c-inhibited-request` | Return CONTROLLER_INHIBITED with no bus call; Feature state byte 48 is 1; preserve the earlier unknown outcome |
| Submit malformed or invalid data while the controller is inhibited | Return MALFORMED or the validation error before CONTROLLER_INHIBITED |
| Unplug/replug with failed then successful controller initialization | Valid INFO reports state 1 until safe initialization; only then report 0. Reacquire ownership and rediscover after each reconnect |
| Write `i2c-reset` while inhibited with cleanup still failing, then after cleanup succeeds | First reset completes with state 1 and no bus call; transfers remain refused. A later reset and fresh state-0 snapshot resume the channel; local cleanup alone does not |
| Deliver an old operational snapshot after unsafe cleanup, or state 1 during post-reset readback | Late data cannot restore readiness; state 1 requires another reset. Other channels remain independent |
| Power up `i2c-info-monitored` on shared wiring, or lose monitoring during a long high data bit | BUS_BUSY without START even after the guard; require STOP or documented all-master quiescence, not USB reset alone |
| At 100 kHz with a 5 us fixture bus-free time, observe STOP at 0 and again at 55 us | Restart qualification at the boundary; no START before 110 us. A competing START just before acquisition yields BUS_BUSY |
| Use confirmed single-master wiring with bit 3 clear or set, then unknown wiring with bit 3 clear | Timed startup permitted in the former; refuse locally in the latter and reject injected requests with BUS_BUSY |
| Qualify a shared 1 kHz monitored channel after a witnessed all-master reset | Require the bus-free interval followed by a 1000 us guard |
| Lose arbitration during addressing, after one ACKed write byte or after one received byte in separate transactions | ARBITRATION_LOST with confirmed counts or `0xffff` for an unknown used direction; never issue STOP |
| Run `i2c-stop-timeout` and `i2c-stop-unsafe-cleanup` | ACKed data is not success without STOP; safe cleanup yields BUS_TIMEOUT with two sent bytes; unsafe cleanup yields INTERNAL and inhibits transfers |
| STOP fails for an unclassified controller error, or fails after an earlier NACK | With safe cleanup report BUS_ERROR for the STOP failure or retain the earlier NACK; unsafe cleanup takes precedence as INTERNAL |
| Hold SDA or SCL low at acquisition, then release it; hold the bus-free interval incomplete | Return BUS_BUSY without START while a line is low; after release observe the full bus-free interval before START |
| Run `i2c-ten-bit-probe` and `i2c-ten-bit-combined` on `i2c1` | Both advertised combinations work; a device unable to support a combination must not advertise it |
| Read I²C Feature `0x10` during assembly, execution and pending Input; attempt SET_REPORT | Static bytes stay identical; bytes 14–15 and 48 reflect one instant, before or after any concurrent transition. Do not wait for the bus or disturb deadlines, ID history or pending result; reject the write |
| Verify I²C descriptor with 19-byte Output and 20-byte Input, then remove Feature `0x10` | `config-asymmetric-report-sizes` works with fixed 64-byte INFO; missing Feature fails discovery without command fallback |
| Explicit ten-bit probe of `0x2ab` on `i2c1` | `S F4 ACK AB ACK P`, no data; discovery never issues probes |
| While the write executes or its result is undelivered, write `i2c-reset` | Reset is accepted: abort with STOP if still in control, no Input for ID 5, ID history empty, clock unchanged; I²C 1 and SPI continue with unchanged ID history and deadlines |
| Send only the first Output of `combined-register-read`, then write `i2c-reset` before expiry | Discard the incomplete request without reply or bus access |
| Queue an old reply in host buffers before the reset completes, or a Feature read started before it | Discard both; require a Feature read started after the reset before resuming transfers |
| Fail cleanup or clock verification during reset, or lack ordered host cancellation | Channel remains isolated; no automatic USB reset or transfer replay; siblings remain usable |
| Send retired command `0x14` (`retired-i2c-sync`) on I²C; write `i2c-reset` variants from `feature_writes` | UNKNOWN_COMMAND with no bus call; only the exact reset write is accepted; others stall and change nothing. SPI recovery still requires coordinated reset or disconnect |
| Prevent old Input draining or make old host Output impossible to cancel and join before the reset | Recovery fails locally and that channel stays out of use; no silent success or automatic USB reset; sibling channels remain usable |
| Reset during execution, then deliver a late driver completion | No stale Input; selects inactive, old sessions invalidated, ID history empty |
| Truncate the SPI INFO bitmap or set bit 7, or return a `channel_id` that differs from the report ID | Host rejects discovery before transfer |
| Set a count above 16 or both counts to zero; truncate the report; set a reserved byte | Host rejects the Device Identity report before using any channel |
| Advertise 16 I²C and 16 SPI channels | Report IDs `0x10..0x1F` and `0x30..0x3F`; the Device Identity report remains 64 bytes with 36 trailing zero bytes |
| Descriptor omits a counted channel's report, declares an extra or reserved report ID, or I²C INFO repeats a different ID at byte 1 | Host rejects discovery and performs no peripheral access |
| Attempt a Device Identity write, or deliver an Input report with another channel's ID and the same transaction ID | Device rejects SET_REPORT; the host routes the report to the other channel, never to the waiting one |
| Read the Device Identity report while a bus transaction is active | Complete the report read without disrupting the transaction |
| Two adapters share a zero or duplicate device ID and channel numbers | Host keeps their handles separate and never merges their channels |
| Usage matches PicoUart but Feature report `0x01` lacks valid OHBP magic and layout | Host rejects the candidate; no bus access |
| At 64 bytes, use a larger-capacity fixture and send 39 then 40 SPI bytes, or 39 then 40 I²C write bytes with and without a read | One then two Output reports, offset 59 on the second; exactly one bus transaction each |
| Advertise `max_write=258`, `max_read=256` and combined support on a synthetic I²C channel with 64-byte reports | `w=258,r=256` uses five Output and five Input reports for one transaction. Otherwise valid requests with `w=259,r=0` or `w=0,r=257` return LIMIT without bus access |
| Raise those advertised limits to 259 and 257 respectively and capacity to 259 | The same two previously oversized requests now succeed; hosts do not clamp to the recommendation |

For `ten-bit-standalone-read` on `i2c1`, read one
byte from `0x2ab`: expect `S F4 ACK AB ACK Sr F5 ACK data NACK P`.
For `spi1` with `cs_high=02`, select 0 idles high and
select 1 low. Exercise each matching polarity and verify no select edges
on either mismatch. Test all four modes with mode bits 4..7 enabled.

## Separate hardware and OS checks (planned)

Opt in only on labelled lab systems with known-safe fixtures. Record board,
firmware, OS, backend, descriptor, wiring and measurement method. Compare
USB captures with expected report bytes and logic-analyser traces with bus
events. Test open contention, unplug/reset, timeouts and actual clock rates.
Verify Feature report GET_REPORT support and report-ID normalization with
hidapi and HidSharp on each OS, including SET_REPORT rejection. Verify
routing by report ID, including two same-family channels, interleaved Input,
interrupt OUT delivery, asymmetric sizes, reset coordination and overlapping
controller traces. Exercise channel reset during busy channels with pending
Input and stale replies on each backend; verify clock changes on a logic analyser.
Record report counts, round-trip latency and sustained
payload rate separately at each tested polling interval.
For the framing benchmark, count reports for 1, 39, 40 and 258 write bytes
and 1, 45, 46 and 256 read bytes at the baseline and alternate sizes.
Compare fixed and alternating clocks, counting SET_CONFIG separately.
Measure recovery with pending Input and sibling traffic, not only an idle reset.
Report untested combinations as untested, never as passing software tests.
