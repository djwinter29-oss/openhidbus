# OHBP conformance plan

[Seed vectors](ohbp-development.json) follow this [format](../../schemas/README.md).
They are reviewable data, not a running suite. All language implementations
must pass the same golden corpus for the roles they implement. Independently
review expected bytes; do not regenerate expectations from the codec under test.

Fixture adapter: two independent OHBP HID interfaces, one I²C controller and
one SPI controller. Both report the same zero device identifier. The I²C
interface supports seven-bit addressing, combined write-read and speed index
0 (100000 Hz). The SPI interface supports mode 0, MSB first, active-low
select 0 and speed index 0 (1000000 Hz). All applicable data maxima are
32 bytes. Both interfaces use a 500 ms fragment gap and 1000 ms execution
bound. No other speeds or features. Default output and input report sizes
are both 64 bytes, including report IDs.

## Hardware-free suite (planned)

Run codecs against exact bytes in both directions, then feed the same
exchanges through a fake HID link, virtual clock and recording bus. Compare
responses, ordered operations and absence of unintended calls. Negative
requests are decoder inputs, not requests a normal host should generate.

| Area | Required cases |
| --- | --- |
| Discovery and evolution | INFO, CAPS, all SPEED indices, absent buses, impossible limits, unsupported versions and commands |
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

## Separate hardware and OS checks (planned)

Opt in only on labelled lab systems with known-safe fixtures. Record board,
firmware, OS, backend, descriptor, wiring and measurement method. Compare
USB captures with expected report bytes and logic-analyser traces with bus
events. Test open contention, unplug/reset, timeouts and actual clock rates.
Report untested combinations as untested, never as passing software tests.
