# OHBP conformance plan

[Seed vectors](ohbp-development.json) follow this [format](../../schemas/README.md).
They are reviewable data, not a running suite. All language implementations
must pass the same golden corpus for the roles they implement. Independently
review expected bytes; do not regenerate expectations from the codec under test.

Fixture adapter: management HID interface 0 and independent OHBP controller
interfaces. Management reports a zero device identifier and firmware 1.2.3.
Management page `0x00` maps `0x10` to USB interface 2 (`i2c`), `0x11`
to 4 (`i2c1`), `0x30` to 3 (`spi`), and `0x31` to 5 (`spi1`). The
nonconsecutive mapping is intentional. Management provides a read-only
64-byte Feature report, without a channel transaction or fragment deadlines.
`i2c` and `spi` have channel ID 0
within their respective families. The I²C
interface supports seven-bit addressing, combined write-read and speed index
0 (100000 Hz). The SPI interface supports mode 0, MSB first, active-low
select 0 and speed index 0 (1000000 Hz). All applicable data maxima are
32 bytes. Both interfaces use a 500 ms fragment gap and 1000 ms execution
bound. Two additional channels use ID 1 in their respective families:
`i2c1` adds ten-bit addressing to `i2c`; `spi1` adds a second speed
(2000000 Hz), modes 1..3, LSB first and active-high select 1 to `spi`.
No other speeds or features. Default output and input report sizes
are both 64 bytes, including report IDs.

Two cases use separate synthetic adapters, not additional interfaces on the
fixture above: `management_spi_only` maps SPI page `0x30` to interface 9;
`management_max` maps fourteen I²C pages `0x10..0x1D` to interfaces 2..15.
Both use management interface 0, the same zero device identifier and
firmware as the main fixture.

## Hardware-free suite (planned)

Run codecs against exact bytes in both directions, then feed the same
exchanges through a fake HID link, virtual clock and recording bus. Compare
responses, ordered operations and absence of unintended calls. Negative
requests are decoder inputs, not requests a normal host should generate.

| Area | Required cases |
| --- | --- |
| Discovery and evolution | Feature report ID, magic, version, 64-byte length and zero padding, page counts and mappings, INFO lengths, rates, polarity padding, unsupported versions and commands |
| Encoding | Every command, endian-sensitive values, minimum, maximum and one past maximum |
| Invalid input | Short headers, inconsistent counts, trailing bytes, reserved bits, overflow, invalid statuses and no dispatch |
| Correlation | Zero, wrap, duplicate and mismatched IDs, stale replies, reset and contention |
| Framing | Exact fit, one byte over, short final slice, padding, asymmetric sizes, gaps, reordering and repeated fragments |
| Multi-interface concurrency | Interleaved reports, same ID on separate interfaces, independent deadlines and overlapping I²C/SPI bus-active intervals |
| I²C | Address modes, repeated START without STOP, final NACK, address/data NACK, arbitration loss and stuck bus |
| SPI | All modes, orders and polarities, byte pairing, single select interval and cleanup on abort |
| Recovery | Partial counts, unknown progress, deadline edges, disconnect after execution, no implicit retry |

Include invalid responses and verify that hosts never expose partial data
as success. Add deterministic state-machine tests before relying on random
input generation. The fake device must keep one state machine per interface
and prove independent controllers can execute concurrently. Record the
repository revision and vector names in failures.

## Required sequencing checks

Use the named vectors as inputs to these additional scenarios, not as
independent runs. Start each row with fresh state and a virtual clock.

| Stimulus | Expected observation |
| --- | --- |
| Send the first Output of `combined-register-read`; wait 499 ms and send the second | One combined call; normal result |
| Repeat with a 500 ms gap | FRAGMENT_TIMEOUT for `0x1234`; late continuation discarded; no bus call |
| Repeat the first Output instead of the continuation | MALFORMED for the original request; no bus call |
| Submit `i2c-write` twice with ID 5, consuming the first result | One write; second result DUPLICATE, empty body |
| Hold that write in Execute, then hold its response unread at the USB endpoint | No new OUT accepted in either state; original reply preserved; another channel can progress |
| Start `combined-register-read` and `spi-two-bytes` using ID `0x1234` on both; hold I²C in stretch while SPI completes | Separate replies; no duplicate; SPI clocks before I²C resumes |
| Lose the `i2c-write` reply; reopen with ordered exclusive access and use `i2c-sync` then INFO with ID 7 | Original outcome unknown; no replay; only I²C 0 quarantined until matching echo and validated INFO |
| While the write executes, start draining Input and submitting SYNC; stall delivery of the write result | OUT remains backpressured until the prior result drains; echo follows it; I²C 1 and SPI continue with unchanged ID history and deadlines |
| Send only the first Output of `combined-register-read`, then both `i2c-sync` Outputs before expiry at report size 19 | Discard the incomplete transfer without reply or bus access; echo only the complete token |
| Queue an old SYNC reply with the same ID and a different token before the new echo | Ignore the stale result; no INFO or transfer until the exact echo |
| Fail cleanup, lose the echo, fail fresh INFO validation or lack ordered host cancellation | Channel remains isolated; no automatic reset or transfer replay; siblings remain usable |
| Attempt SYNC on SPI after uncertain completion | Host must not attempt this; SPI still requires coordinated reset or disconnect. `i2c-sync-on-spi` tests rejection on an idle SPI decoder |
| Reset during execution, then deliver a late driver completion | No stale Input; selects inactive, old sessions invalidated, ID history empty |
| Truncate the SPI INFO bitmap or set bit 7, or swap its Application usage | Host rejects discovery before transfer |
| Set a count above 14, a combined count above 14 or both counts to zero; truncate the report; duplicate, skip, reorder or reserve a page; duplicate an interface or use management's interface | Host rejects the Feature report before opening any controller |
| Advertise 14 I²C channels and no SPI channels | Pages end at `0x1D`; the full Feature report remains 64 bytes with eight trailing zero bytes |
| Map a page to another USB parent, wrong usage, wrong INFO family or channel ID | Host rejects the route and performs no peripheral access |
| Attempt a management Feature write or route a channel reply to another interface with the same transaction ID | Management rejects SET_REPORT; the host never associates a reply with another interface |
| Read the common Feature report while a bus transaction is active | Complete the report read without disrupting the transaction |
| Two adapters share a zero or duplicate device ID and channel numbers | Host uses verified USB parent, never combines their interface mappings |
| Management usage matches PicoUart but the Feature report lacks valid OHBP magic and layout | Host rejects the candidate; no bus access |
| At 64 bytes, use a larger-capacity fixture and send 39 then 40 SPI bytes, or 37 then 38 I²C write bytes with and without a read | One then two Output reports, offset 59 on the second; exactly one bus transaction each |
| Advertise `max_write=258`, `max_read=256` and combined support on a synthetic I²C channel with 64-byte reports | `w=258,r=256` uses five Output and five Input reports for one transaction. Otherwise valid requests with `w=259,r=0` or `w=0,r=257` return LIMIT without bus access |
| Raise those advertised limits to 259 and 257 respectively | The same two previously oversized requests now succeed; hosts do not clamp to the recommendation |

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
routing by usage and interface, including two same-family channels,
interrupt OUT delivery, asymmetric sizes, reset coordination and overlapping
controller traces. Record report counts, round-trip latency and sustained
payload rate separately at each tested polling interval.
Report untested combinations as untested, never as passing software tests.
