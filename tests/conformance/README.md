# Historical OHBP 0.1-era conformance corpus

This runnable corpus targets the historical OHBP 0.1 protocol and must
not be cited as v1 conformance evidence. The v1 scenario plan is in
[`docs/reference/openhidbus-conformance.md`](../../docs/reference/openhidbus-conformance.md).

[Seed vectors](ohbp-development.json) follow this [format](../../schemas/README.md).
Run `python3 -m unittest discover -s tests/conformance -p 'test_*.py'`
from the repository root. These standard-library checks exercise Device
Identity, I²C INFO and SPI INFO vectors, Feature writes, the `i2c_cases`
and `spi_cases` exchanges against models of each validation order, the
asynchronous channel reset on both families, the SPI clock ceiling, and
I²C acquisition traces. If `jsonschema` is installed they also validate
the corpus against the [vector schema](../../schemas/ohbp-vectors.schema.json);
otherwise that test is skipped. They do not exercise a host backend or
real firmware. All language implementations must pass the same golden
corpus for the roles they implement. Independently review expected bytes;
do not regenerate expectations from the codec under test.

## Unassigned-profile byte-counter vectors

The separate [I²C byte-counter vectors](ohbp-i2c-counters-draft.json)
exercise historical INFO offsets and best-effort counter bounds. Run
`python3 -m unittest discover -s tests/conformance -p 'test_i2c_counter_draft.py'`.
Each event sequence may span transactions; a valid sample is one permitted
best-effort result, not a required exact count. The vectors use a small fake
model, not firmware, and are not part of the existing development corpus.

## I2C sentinel coverage

The OHBP v1 specification includes count-prefixed reads and read-direction
probes. Their scenarios and illustrative message bytes are
documented in the [v1 conformance plan](../../docs/reference/openhidbus-conformance.md#i2c-sentinel-coverage).
The Python host project has focused v1 report vectors in
[`host/python/tests/vectors/ohbp-v1-identity-info.json`](../../host/python/tests/vectors/ohbp-v1-identity-info.json)
and transfer vectors in
[`host/python/tests/vectors/ohbp-v1-transfer.json`](../../host/python/tests/vectors/ohbp-v1-transfer.json),
including Device Identity and INFO reports, I²C sentinel forms, SPI exchanges,
and rejected malformed response cases. Python pytest, the .NET tests and
selected Rust codec tests consume those fixtures; they are reusable byte vectors,
not yet a complete cross-implementation v1
conformance corpus. They provide vector-level host-codec evidence only, not
backend, device, or hardware evidence. The historical corpus is unchanged and
must not be presented as testing v1.

## Evidence levels

Conformance evidence has four separate levels. A pass at one level does
not imply a pass at another level:

| Level | Evidence | Permitted claim |
| --- | --- | --- |
| Vector | A fake or codec passes the named corpus | Wire encoding and state decisions match the named fake |
| Host | A HID backend passes host vectors and an OS-specific harness | That backend forwards or rejects reports as tested |
| Device | A firmware implementation passes fake vectors and recorded bus traces | The tested controller and firmware perform the tested bus behavior |
| Hardware | A lab system records a USB capture and instrumented bus trace | The named board, firmware, target, OS, and backend pass the named cases |

A report, release note, or status page MUST name omitted evidence
explicitly. It MUST NOT describe an implementation as hardware-verified,
USB-verified, or OS-compatible unless the relevant hardware evidence exists.

For a frozen minor, the evidence record SHOULD include the protocol
major/minor, repository revision, implementation name and revision,
board and firmware revision, operating system and host backend, USB and
endpoint parameters, wiring, test fixture, logic-analyser configuration,
named vectors, pass/fail counts, and any omitted combinations.

## Deadline and scheduling thresholds

The fake deadline harnesses are repeatable gates for state and abort
ordering; they are not measurements of USB or host latency.

* Set a virtual deadline to the reported `operation_ms` and cover at
  least zero, one microtick before, exactly at, and one microtick after
  the cutoff.
* At the exact cutoff, an incomplete operation aborts or returns
  BUS_BUSY for I²C acquisition; it is not deferred until host polling.
* Under simultaneous work on every advertised channel, every result
  ready and cleanup path MUST meet its channel-local deadline.
* When IN polling resumes after stalled delivery, the device MUST deliver
  every ready channel response without starvation.
* Reset completion MUST publish one epoch increment within
  `operation_ms` of its accepted reset write, and a joining reset MUST
  not restart or extend the cleanup deadline.
* Host waits MUST add documented delivery and scheduling margin to
  `operation_ms`; they must not assume universal HID polling intervals.

The historical vectors and checks use five-byte transaction
IDs (`seq` and 32-bit `epoch`, STALE_EPOCH, `seq` wrap without epoch
wrap), the commands `0x20` and `0x40`, SPI directions and payload, the
INFO layouts with `report_size`, `clock_hz` at offset 16 and two
diagnostic counters, and single-master acquisition.

Fixture adapter: one OHBP HID interface with 64-byte reports. The Device
Identity report (Feature `0x01`) reports a zero device identifier,
firmware 1.2.3, two I²C and two SPI channels.

| Fixture | Reports | Starting INFO |
| --- | --- | --- |
| `i2c` | Feature `0x20`, data `0x21` | `i2c-info`: write-read only, 32/32 bytes, 1000 ms, `clock_hz` 100000, `std_clocks` 100 kHz, single master, no stretch limit |
| `i2c1` | Feature `0x22`, data `0x23` | `i2c1-info`: adds ten-bit and probe; starts at 400 kHz; `std_clocks` 100 and 400 kHz; `stretch_ms` 25 |

Both I²C fixtures accept only their `std_clocks` rates and start with
`reset_epoch` 0. A case with `info` starts from that INFO instead, for
example `i2c-inhibited-request` from `i2c-info-inhibited`.

| Fixture | Reports | Starting INFO |
| --- | --- | --- |
| `spi` | Feature `0x40`, data `0x41` | `spi-info`: mode 0, MSB first, one active-low select, `max_exchange` 32, 1000 ms, `clock_hz` 1000000, `min_hz` 250000, `max_hz` 1000000 |
| `spi1` | Feature `0x42`, data `0x43` | `spi1-info`: all four modes, LSB first, two selects with select 1 active-high (`cs_high` `02`), `max_exchange` 32, 1000 ms, `clock_hz` 2000000, `min_hz` 500000, `max_hz` 8000000 |

Both SPI fixtures start with state 0 and `reset_epoch` 0. The test model
lets `spi` produce 250000 and 1000000 Hz and `spi1` 500000, 1000000,
2000000 and 8000000 Hz;
these are model choices, not wire values.

Two cases use separate synthetic adapters, not additional channels on the
fixture above: `adapter_spi_only` has one SPI channel and no I²C channels;
`adapter_max` has the maximum of eight channels per family.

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
| Correlation | Zero `seq`, `seq` wrap, duplicate and mismatched IDs, stale and current epochs, stale replies, channel reset and contention |
| Report length | Descriptor-sized logical reports, observable short and overlong transfers, API buffers versus USB bytes, independently sized channels |
| Multi-channel concurrency | Interleaved reports of different report IDs, same transaction ID on separate channels, independent deadlines and overlapping I²C/SPI bus-active intervals |
| I²C | Address modes, repeated START without STOP, final NACK, address/data NACK, arbitration loss and stuck bus |
| SPI | All modes, orders and polarities, byte pairing, single select interval, clock ceiling and committed `clock_hz`, deassertion on abort or reset, no I²C-only statuses |
| Recovery | Partial counts, unknown progress, deadline edges, disconnect after execution, no implicit retry |

Include invalid responses and verify that hosts never expose partial data
as success. Add deterministic state-machine tests before relying on random
input generation. The fake device must keep one state machine per channel
and prove independent controllers can execute concurrently. Record the
repository revision and vector names in failures.

### Report framing model

[`test_framing.py`](test_framing.py) models the device side of
[report framing](../../docs/reference/openhidbus-protocol.md) packet
by packet: transfer end, discards, zero bytes after a report, and recovery
from an abandoned Output. It is a model of the rules, not evidence about a
USB stack, host backend or board. These scenarios still need a
controllable backend or hardware:

| Stimulus | Required observation |
| --- | --- |
| End a host process during a 271-byte Output, then open the adapter again | The new owner resets every channel, sends one flush, and its first request executes once |
| Delay an old IN completion past reset and a later generation's response arming | The old completion does not release or replace the later response; started reports are not interleaved |
| Report the OUT transfer of a new request before the IN completion of the previous response | The request is accepted |
| Delay an earlier Feature write in the host, then complete a later INFO read or reset | Neither later result is treated as a fence for the earlier write; channel remains unusable until ordering is established |

## Required sequencing checks

Use the named vectors as inputs to these additional scenarios, not as
independent runs. Start each row with fresh state and a virtual clock.

| Stimulus | Expected observation |
| --- | --- |
| Acquire a channel after a process crash or with no evidence of clean release | No clock write or command before `i2c-reset` completes, shown by a changed `reset_epoch` and state 0; fail closed if old I/O cannot be fenced |
| Write `i2c-reset` and poll INFO | The SET_REPORT completes at once; INFO shows state 2 until the reset finishes, then the new epoch with state 0 or 1 in one snapshot |
| Stall or time out `i2c-reset`, then write it again | Repeating is safe; the epoch increments once when the last reset completes; no automatic transfer retry |
| Start from `i2c-info-epoch-255` and reset | The epoch advances to 256 without wrapping |
| Deliver a Feature read started before the reset, showing the old epoch and state 0 | Host keeps waiting; state 0 alone never ends recovery |
| Leave `i2c-write` buffered in the OUT endpoint, then reset | The Output is discarded, never executed |
| Send an Output report while the reset is in progress | Discarded without reply or ID record |
| Arm the response to `i2c-write` on the IN endpoint so it cannot be withdrawn, then reset | Device publishes the new epoch without waiting for delivery; the host discards the old report by its epoch; the next request uses the new epoch with `seq` 1 and succeeds |
| Reset while `i2c-write` executes | Abort with STOP if still in control; no Input for that request; ID history empty; clock unchanged; sibling channels unaffected |
| Complete `i2c-write` with `seq` 5, resubmit the same `id`, reset, submit the old `id`, then `seq` 5 with the new epoch | DUPLICATE with no bus call; after the reset STALE_EPOCH with no bus call, then normal execution |
| Hand a channel to a new owner (`i2c-duplicate-id`, `spi-duplicate-id` show the collision it prevents) | The new owner resets and drains before its first request, so the device holds no ID history; its first `id` carries the new epoch, so the previous owner's reports cannot match |
| Receive DUPLICATE for a request the host did not knowingly repeat | Completion is uncertain; quarantine the channel and report it, never resend automatically |
| On `spi1`, write `spi1-clock-ceiling-1500000`; on `spi`, write `spi-clock-ceiling-max` (`ff ff ff ff`) | Accepted; INFO shows `spi1-info-after-set` (`clock_hz` 1000000), and on `spi` its `max_hz` |
| On `spi1`, write 499999 Hz and `spi-clock-below-min` on `spi` (below `min_hz`); write `spi-clock-in-reserved-bytes`; write any clock while resetting or inhibited | Stall (below `min_hz`, reserved bytes, not Idle); `clock_hz` unchanged |
| Write `reset` 2 on any channel | Stall: 0.1 defines only `reset` 1; no reset and no bus traffic |
| Reset `spi1` while an exchange holds select 1 asserted | Clocking stops and the select is deasserted before the new epoch; no Input for the aborted exchange |
| Run `spi1-partial-timeout`, `spi1-bus-error-unknown-progress` and `spi-unsafe-cleanup` | Progress 1 or `0xffff` with no data returned; INTERNAL with count 0 leaves INFO state 1 until a reset succeeds |
| Deliver an SPI response with status `07`, `10`, `11` or `12`, changed `flags` or `cs`, or on OK a count other than requested, a body without RX, or bytes beyond `count` with RX | Host treats it as a protocol error |
| Run `spi-write-only`, `spi-read-only`, `spi-read-only-zero-fill`, `spi-read-only-byte-after-fill`, `spi-read-only-count-above-data`, `spi-no-direction`, `spi-no-direction-padding-first` and `spi-read-only-zero-count` | The payload is `count` bytes with TX and one fill byte without it; padding is checked before directions and count; `count` without TX is bounded only by `max_exchange`; the OK body carries `count` bytes only with RX |
| Send `i2c-zero-id` | No response and no bus call; the host sees a timeout |
| Run `i2c-stale-epoch`, `i2c-stale-epoch-before-command`, `spi-stale-epoch`, `i2c-zero-seq-stale-epoch` and `spi-zero-seq-stale-epoch` | STALE_EPOCH before the command check with no bus call; `seq` zero is discarded whatever the epoch |
| After a reset the host did not request, send the next request with the confirmed epoch | STALE_EPOCH; the host reports an ownership error, does not resubmit and resets before its next request, which uses the new epoch and `seq` 1 |
| Deliver an Input report with the current epoch but another `seq` while a request is outstanding | Counted as stale and reported as a possible ownership or device fault; the outstanding request keeps waiting |
| Hold `i2c-write` in Execute, then hold its response unread; meanwhile send another I²C 0 request and an SPI 0 request | The extra I²C 0 Output is discarded without reply or ID record; original reply preserved; the shared OUT endpoint keeps accepting reports and SPI 0 progresses |
| Start `combined-register-read` and `spi-two-bytes` using `id` `0x0101` on both after one reset each; hold I²C in stretch while SPI completes | Separate replies; no duplicate; SPI clocks before I²C resumes |
| On `i2c1`, write 100 kHz, then 10 kHz | 100 is accepted (listed in `std_clocks`); 10 stalls and the clock stays 100 |
| Write a clock while the channel is resetting, inhibited or not Idle | Stall; clock unchanged |
| Write `i2c-clock-above-1mhz` and `i2c-clock-in-reserved-bytes` | Stall: above Fast-mode Plus, or a clock outside bytes 16..19 |
| Read `i2c-info-clock-above-1mhz`, `i2c-info-reserved-bytes-8-9`, `i2c-info-reserved-byte-20` and `i2c-info-reserved-byte-32`; read `i2c-info-diagnostics` | Reject the first four; accept the last and expose `transactions` and `faults` |
| Write `i2c-info-written-back` | Stall: a read INFO report is never a valid write |
| Read INFO during assembly, execution and pending Input | Clock, state and epoch reflect one instant; reads do not disturb deadlines, ID history or the pending result |
| Run `i2c-info-std-clock-over-budget` and `i2c-info-tight-budget` | A listed standard clock must satisfy the execution budget |
| Run `i2c-read-address-nack` and `i2c1-probe-nack` | Read-address NACK after Sr keeps `write_count` 1; first-address NACK reports 0 and 0; the response echoes `address` |
| Run `i2c-address-reserved-bits`, `i2c-ten-bit-reserved-bits`, `i2c-reserved-address` and `i2c-seven-bit-address-too-large` | MALFORMED for reserved `address` bits 10..14; INVALID for a seven-bit value outside `0x08..0x77`; no bus activity |
| Controller reports a NACK without phase or write progress (`i2c-unclassified-nack`) | BUS_ERROR, `0xffff` sent and zero received on a write; no retry |
| Run `i2c1-stretch-limit` with SCL held 30 ms | BUS_TIMEOUT before `operation_ms`: `stretch_ms` 25 plus the 4 ms tolerance is exceeded. A 25 ms low period must not abort |
| Submit `i2c-short-report` and `i2c-long-report` | Both are discarded with no response and no ID record. These are report-level inputs; packet behaviour is covered by `test_framing.py` |
| Hold SDA low on `i2c1`, submit a write, reset, then submit it again | BUS_BUSY without START both times; the reset issues no SCL pulses |
| Leave the response to `i2c-write` unread in the OS buffer, reset, then send the next request | The host drains the queued report after the new epoch; even undrained, its `id` cannot match because it carries the old epoch |
| Run `i2c1-stretch-within-limit` | A 25 ms stretch (equal to `stretch_ms`) is not aborted and returns OK |
| Reset twice with cleanup still failing | The host reports the channel inhibited after the second state 1 and sends no further reset without explicit user action |
| After unsafe cleanup (`i2c-stop-unsafe-cleanup`), submit `i2c-inhibited-request` | INTERNAL, then CONTROLLER_INHIBITED with no bus call; INFO state 1 |
| Submit malformed or invalid data while the controller is inhibited | Return MALFORMED or the validation error before CONTROLLER_INHIBITED |
| Reset while inhibited with cleanup still failing, then after cleanup succeeds | First reset completes with state 1 and no bus call; a later reset with state 0 resumes the channel; local cleanup alone does not |
| Unplug/replug with failed then successful controller initialization | Valid INFO reports state 1 until safe initialization; only then 0. Reacquire ownership and rediscover after each reconnect |
| Read INFO with `topology` 0 | The host rejects the INFO and never uses the channel |
| On `i2c-info`, lines high from 0 us | BUS_BUSY at 54 us, START at 55 us; after its own STOP, only the 5 us bus-free time |
| Qualify a 1 kHz channel after a channel reset | Require the bus-free interval followed by a 1000 us guard |
| Lose arbitration during addressing, after one ACKed write byte (`i2c-arbitration-lost`) or after one received byte | ARBITRATION_LOST with confirmed counts or `0xffff` for an unknown used direction; never issue STOP |
| Run `i2c-stop-timeout` and `i2c-stop-unsafe-cleanup` | ACKed data is not success without STOP; safe cleanup yields BUS_TIMEOUT with three sent bytes; unsafe cleanup yields INTERNAL and inhibits transfers |
| STOP fails for an unclassified controller error, or fails after an earlier NACK | With safe cleanup report BUS_ERROR for the STOP failure or retain the earlier NACK; unsafe cleanup takes precedence as INTERNAL |
| Hold SDA or SCL low at acquisition, then release it | BUS_BUSY without START while a line is low; after release the full qualification before START |
| Run `i2c-ten-bit-probe` and `i2c-ten-bit-combined` on `i2c1` | Both advertised combinations work; a device unable to support a combination must not advertise it |
| Explicit ten-bit probe of `0x2ab` on `i2c1` | `S F4 ACK AB ACK P`, no data; discovery never issues probes |
| Send `retired-i2c-sync`, `i2c-unknown-command`, `retired-spi-info-command` and `spi-retired-info-command` | UNKNOWN_COMMAND with no bus call |
| Prevent Input draining or make host Output impossible to cancel and join before the reset | Recovery fails locally; no silent success or automatic USB reset. If a report on the interface exceeds 64 bytes, sibling Output also stops |
| Run the `spi-info-*` reject vectors: no mode, `max_exchange` 0 or above 53, `report_size` mismatch, selects 0 or 9, polarity above `cs_count`, `clock_hz` 0, nonzero current reserved bytes, `min_hz` 0, `min_hz` above `clock_hz`, `clock_hz` above `max_hz`, budget failing at `min_hz`, or reserved bits | Host rejects discovery before transfer |
| Read `i2c-info-newer-minor` or `spi-info-newer-minor` as a host implementing an older minor revision | Accept; ignore defined-later bits and bytes. The `*-unknown-state` variants are still rejected |
| Set a count above 8 or both counts to zero; truncate the report; set a reserved byte | Host rejects the Device Identity report before using any channel |
| Descriptor omits a counted channel's report or declares an extra or reserved report ID | Host rejects discovery and performs no peripheral access |
| Attempt a Device Identity write, or deliver an Input report with another channel's ID and the same transaction ID | Device rejects SET_REPORT; the host routes the report to the other channel, never to the waiting one |
| Read the Device Identity report while a bus transaction is active | Complete the report read without disrupting the transaction |
| Two adapters share a zero or duplicate device ID and channel numbers | Host keeps their handles separate and never merges their channels |
| Usage matches PicoUart but Feature report `0x01` lacks valid OHBP magic and layout | Host rejects the candidate; no bus access |
| Pass a 63- or 65-byte Output write through an instrumented backend, with `R_i=64` | Record whether the backend delivers, pads or rejects it and what the device receives. A 65-byte write reaches a 64-byte-only adapter as two transfers; the second is discarded |
| At 64 bytes, send `i2c-maximum-write` and `i2c-over-limit-write` | 32 payload bytes in one report succeed; 33 return LIMIT without bus access |
| Advertise `max_write=258`, `max_read=256` with paired `R_i=271` for the channel | `w=258,r=256` uses one complete Output and one complete Input report; one more byte in either direction returns LIMIT |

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
For throughput, count one Output and one Input report per transaction at
the baseline and alternate sizes, for the smallest and largest transfers.
Compare fixed and alternating clocks, counting SET_CONFIG separately.
Measure recovery with pending Input and sibling traffic, not only an idle reset.
On TinyUSB, verify whether an armed IN transfer can be withdrawn on reset.
On each backend, verify that an Input report sent before the new epoch is
already queued, and drainable, when the epoch is read.
Check SCL-low timing against the `stretch_ms` tolerance.

### Windows HIDClass gate (planned)

This planned mixed-size-report gate applies to the earlier 0.1-era design,
not the fixed 64-byte v1 profile. A v1 backend-validation plan is in the
[v1 conformance plan](../../docs/reference/openhidbus-conformance.md).
This legacy gate has not been run. Two public sources suggest what to look for, but neither
shows the USB bytes for this descriptor:

* [`HIDP_CAPS`](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/hidpi/ns-hidpi-_hidp_caps)
  gives the longest Input, Output and Feature report in a collection;
* Microsoft's [HID client sample](https://github.com/microsoft/Windows-driver-samples/blob/main/hid/hclient/report.c)
  reads with a buffer of `InputReportByteLength`.

### Evidence so far

* **Second implementation.** The [C# codec](../../host/dotnet/README.md)
  was written from the specification text and passes every shared vector.
  It has the same author as the vectors. A codec by someone else is still
  needed for independent review.
* **Linux hidraw.** [`tests/backend/linux_hidraw_uhid.py`](../backend/linux_hidraw_uhid.py)
  is opt-in, needs root and Linux `/dev/uhid` and touches no hardware. It
  creates a virtual vendor-defined device with report ID `0x21` and 64-byte
  reports. On kernel 7.0.0-42-generic it gave the same results on each
  run:
  * a newly opened or reopened handle receives no Input report sent
    before it opened;
  * Input queued while a handle is not read stays drainable;
  * every open handle receives its own copy of each Input report;
  * each handle queues 63 reports and drops newer ones when full;
  * 63- and 65-byte Output writes reach the device unchanged, so the
    device must discard them itself.

  The script exits nonzero if the reset and handoff guarantees fail. It
  does not cover real USB timing, interrupt OUT, Feature reports, hidapi,
  HidSharp, Windows or macOS.

No firmware, USB capture, bus trace, TinyUSB or Windows/macOS evidence
exists yet. The repository has no OHBP firmware, and this was not built
here: no Pico SDK, no spare target board or logic analyser, and no
Windows or macOS host were available.
Report untested combinations as untested, never as passing software tests.
