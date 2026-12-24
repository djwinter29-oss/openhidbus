# Project status

OpenHIDBus is an experimental, proposed open protocol. It is not an
officially recognised USB standard. This repository has no stable release,
host library package, reference firmware release or verified hardware/OS
compatibility claims.

The [protocol specification](../spec/openhidbus-protocol.md) is the normative
reference for the current design, not a release-readiness statement. Open
design questions remain in that document and require resolution or explicit
deferral before a stable release.

## Version and release policy

Development design changes do not receive incremental protocol version
numbers. The current design and seed vectors use wire major/minor `(0,0)`;
that fixed marker is not a release version and does not distinguish
incompatible edits. Development implementations and vectors from different
repository revisions are not guaranteed to interoperate. Use matching
revisions when testing.

The current discovery layout replaces the earlier 21-byte INFO and
separate CAPS/SPEED queries. Command `0x02` (formerly GET_CONFIG) is
unassigned; `0x03` remains I²C SET_CONFIG.
Update both peers and fixtures together: validate the whole INFO table,
check SPI `bus_type`, `channel_id` and fixed per-select polarity
instead of the old SPI feature bit 1. Do not fall back on a length guess.
Firmware versions such as 1.2.3 are independent of protocol and package
releases.

An adapter now exposes one OHBP HID interface instead of a management
interface plus one interface per channel. Report ID `0x01` is the
read-only 64-byte Device Identity Feature report (formerly the management
report, later called Adapter INFO). Besides identity and versions it now
carries only I²C and SPI channel counts; the page-to-interface
table and Application usages `0x0010`/`0x0020` are retired. I²C channel `i`
uses report ID `0x10 + i` and SPI channel `i` uses `0x30 + i` for Output,
Input and, on I²C, the INFO Feature report, replacing report IDs
`0x01`/`0x02`/`0x03`. I²C INFO byte 1 now repeats the report ID. All
channels share `R_out`, `R_in` and one endpoint pair; a busy channel's
Output reports are discarded instead of backpressured. Per-channel INFO does not
repeat adapter identity or firmware version. Update both peers and fixtures
together; the `(0,0)` marker does not distinguish these discovery changes.

I²C discovery now requires a read-only Feature report for each I²C channel
instead of the SPI INFO command. Update descriptors and both peers together:
the table carries at most 16 rates in kHz and includes
buffer capacity and the current clock. Feature flags now occupy one byte,
the rate count moves to byte 3 and bytes 14–15 hold the clock. SET_CONFIG
still echoes two clock bytes. Reject old layouts; do not try a fallback.
The earlier 24-rate draft is incompatible for channels advertising more
than 16 rates or rates above 1000 kHz. Advertise a supported subset and
recheck the execution budget at the slowest rate. Update draft peers
together for monitored acquisition (bit 3), live controller state (byte
48) and CONTROLLER_INHIBITED (`0x0a`). Only bytes 49..63 remain reserved
in the extension area. The capability does not identify the bus topology.

I²C uses a firmware-initialized per-channel clock, not an inline speed
index. The six-byte transfer prefix uses a new opcode `0x15` so an older
`0x13` request cannot be parsed as a different transaction. Zero lengths
now request an optional explicit probe. Upgrade hosts, firmware and vectors
together; never guess layouts or retry old commands. SPI and HID framing
are unchanged.

I2C_SYNC (`0x14`) and its token are removed; `0x14` now returns
UNKNOWN_COMMAND. I²C recovery is a channel reset written to offset 10 of the
channel's INFO Feature report: it aborts and discards work, clears ID
history and keeps the clock. Hosts reset after acquiring ownership, after
unknown completion and to clear inhibition. Update hosts, firmware and
vectors together.

The intended first stable release is repository tag `v1.0.0`, after the
protocol is reviewed and frozen. That release will assign wire major/minor
`(1,0)`. Patch-level release numbers are repository metadata and do not alter
wire behavior. Any later wire-compatible or incompatible changes must follow
the major/minor rules in the specification.
