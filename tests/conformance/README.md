# OHBP conformance plan

[Seed vectors](ohbp-0.1.json) follow this [format](../../schemas/README.md).
They are reviewable data, not a running suite. All language implementations
must pass the same golden corpus for the roles they implement. Independently
review expected bytes; do not regenerate expectations from the codec under test.

Fixture device: both buses, seven-bit I²C with combined support at index 0
(100000 Hz), SPI mode 0, MSB first, active-low select 0 at index 0
(1000000 Hz). All applicable data maxima are 32 bytes. Use a zero device
identifier, 500 ms fragment gap and 1000 ms execution bound. No other
speeds or features. Default report size 64 including ID.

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
| I²C | Address modes, repeated START without STOP, final NACK, address/data NACK, arbitration loss and stuck bus |
| SPI | All modes, orders and polarities, byte pairing, single select interval and cleanup on abort |
| Recovery | Partial counts, unknown progress, deadline edges, disconnect after execution, no implicit retry |

Include invalid responses and verify that hosts never expose partial data
as success. Add deterministic state-machine tests before relying on random
input generation. Record the draft revision and vector names in failures.

## Separate hardware and OS checks (planned)

Opt in only on labelled lab systems with known-safe fixtures. Record board,
firmware, OS, backend, descriptor, wiring and measurement method. Compare
USB captures with expected report bytes and logic-analyser traces with bus
events. Test open contention, unplug/reset, timeouts and actual clock rates.
Report untested combinations as untested, never as passing software tests.
