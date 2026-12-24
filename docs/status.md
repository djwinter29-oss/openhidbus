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
numbers. `(0,0)` appears in this history only as a historical marker for
development revisions; it is not an assigned release version and does not
distinguish incompatible edits. Development implementations and vectors
from different repository revisions are not guaranteed to interoperate.
Use matching revisions when testing.

The current draft is **OHBP 0.1**, identified in the Device Identity
report by `protocol_major = 0` and `protocol_minor = 1`. Conformance
corpora MUST record their represented wire version; an implementation
passes 0.1 vectors only if it implements that exact draft, not merely
because it shares an earlier `(0,0)` historical marker. No stable release
exists until this protocol is frozen and its independent implementation
evidence is recorded.

The current 0.1 draft uses a five-byte transaction ID: `seq` followed by
a 32-bit `reset_epoch` that increments without wrapping. Both channel INFO
layouts also carry descriptor-derived `report_size`, and data report
headers use the resulting 51-byte I²C and 53-byte SPI payloads at
`R_i = 64`. Per-channel report sizes remain firmware-selected from the
family-specific bounds up to 1023 bytes. If any report exceeds 64 bytes,
no report on that adapter may be a multiple of 64. All peers, examples and fixtures
must use this layout; the earlier historical layout entries below are not
current encodings.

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

The I²C channel reset is now asynchronous: the control request completes
at once, `controller_state` 2 means resetting, and completion is published
by the new `reset_epoch` (offset 11). I²C INFO also gains `std_clocks`
(offset 12), `topology` (offset 13) and `stretch_ms` (offsets 14–15);
the reserved area was then offsets 16..62. An address byte with R/W 1 now
returns INVALID instead of MALFORMED, and monitored multi-master
acquisition is an optional section gated by feature bit 3. These are
incompatible with earlier `(0,0)` drafts. The I²C exchange vectors now use
the flat data report in `i2c_cases`; SPI vectors are unchanged.

A second I²C review added: `line_state` at INFO offset 16 (reserved area
now 17..62); an optional bus clear (`reset` 2, feature bit 4, single
master only, never automatic); a `stretch_ms` tolerance; a guard of
`max(50, ceil(1000 / clock_khz))` µs; a single I²C request-processing
order; silent discard of Output reports whose length is not `R_out`; a
reset time bound excluding unwithdrawable Input; and a host limit of one
extra reset on an inhibited result. `topology` 1 may now be the
documented default of a general-purpose adapter and must be shown to
users. These are incompatible `(0,0)` changes. No independent
implementation or hardware evidence exists yet.

A third review added the I²C recovery limits: the host is not expected
to recover every failure, only to detect and report it. Hosts now
continue their transaction-ID sequence across channel resets and drain
queued Input, so a stale response cannot match a new request. Released
minors may assign the reserved bits of `features`, `std_clocks` and
`line_state`, which newer-minor hosts ignore. The abort cutoff overrides
the `stretch_ms` lower bound.

A fourth review and the SPI redesign made SPI mirror I²C, again
incompatibly at `(0,0)`. SPI channel `i` now has an INFO Feature report
`0x20 + 2i` and a flat data report `0x21 + 2i` (formerly `0x30 + i`), with
no fragmentation, fragment gap, speed index or SPI INFO command: the
retired `0x01` returns UNKNOWN_COMMAND and `0x09` (FRAGMENT_TIMEOUT) is
unassigned. The SPI clock is a per-channel ceiling with the
committed rate reported; the channel reset, `reset_epoch`,
`controller_state`, CONTROLLER_INHIBITED and the recovery limits now apply
to both families, replacing the SPI handoff exception. Hosts start each
session at an unpredictable nonzero transaction ID and reset and drain at
every handoff. The automatic USB-reset escalation and unbounded BUS_BUSY
retry are removed. Vectors moved to `spi_cases` with a JSON schema.

First evidence: a hardware-free [C# codec](../host/dotnet/README.md) by the
vector author passes every shared vector, and an opt-in Linux hidraw
check through `/dev/uhid` confirms the Input queueing that channel reset
relies on, per-handle 63-report queues and unchanged wrong-length Output
writes. Every holder of a shared handle must now read continuously.
Firmware, USB, bus, Windows and macOS evidence is still missing; see the
[conformance plan](../tests/conformance/README.md#evidence-so-far).

Report IDs moved, again incompatibly at `(0,0)`: each family now owns a
32-ID block aligned to `0x20`. I²C channel `i` uses Feature `0x20 + 2i`
and data `0x21 + 2i` (formerly `0x10`/`0x11 + 2i`); SPI uses `0x40 + 2i`
and `0x41 + 2i` (formerly `0x20`/`0x21 + 2i`). `0x02..0x1F` stay reserved
for adapter-wide reports, `0x30..0x3F` and `0x50..0x5F` for their families,
and `0x60..0xFF` for future families. Command codes are unchanged.

The I²C data report gained a dedicated `address` field, also incompatible
at `(0,0)`: `id`, `cmd`, `address` (u16; bits 0..9 address, bit 15 ten-bit,
bits 10..14 reserved), `write_count`, `read_count`, then `data` at offset 9.
The address no longer occupies `data` and is never counted; responses echo
it. The host no longer encodes R/W, so the former R/W-1 INVALID case is
gone; a reserved address bit is MALFORMED. At 64 bytes, `max_read` falls
from 56 to 54 and the minimum `R_in` rises from 9 to 11.

The profile was then cut back, incompatibly at `(0,0)`, to keep 0.1
small. The I²C bus clear (`reset` 2, feature bit 4), monitored
multi-master acquisition (feature bit 3) and `line_state` are removed:
`reset` accepts only 1, I²C feature bits 3..7 and INFO bytes 16..23 are
reserved, and a `topology` 0 channel rejects every request with
UNSUPPORTED. Diagnostics shrink to `transactions` (offset 24), `faults`
(28) and `resets` (32); offsets 36..62 are reserved in both families.
These features are listed as [open questions](open-questions.md).

A following review made `topology` 0 reserved: a 0.1 device never
exposes a shared or unknown I²C bus as a channel, and hosts reject INFO
with any `topology` other than 1. `faults` now counts only executed
requests, so it never exceeds `transactions`, and the INFO extension
policy, renamed the layout extension policy, also covers the Device
Identity reserved bytes. These are `(0,0)` draft changes.

The next review closed transport gaps at `(0,0)`: Output reports with an
ID of no advertised data report are discarded, other HID class requests
never change OHBP state, USB suspend preserves channel state, and low
speed is excluded. A request's ID is recorded as last completed when its
response is armed. Fixtures and code do not yet cover these rules.

A further `(0,0)` change binds transaction IDs to the channel epoch:
`id` byte 0 is a nonzero `seq` and byte 1 must equal `reset_epoch`,
otherwise the device returns the new status `0x02` STALE_EPOCH. Hosts
restart `seq` at 1 after each confirmed reset instead of continuing an
unpredictable 16-bit sequence, so stale reports are rejected
deterministically. The SPI request payload is now defined by TX alone:
`count` bytes with TX set, otherwise exactly one fill byte, so padding
is checked even for invalid directions. Request-processing steps shift by
one. The wire examples, the shared data-report vectors, the Python
models and the C# codec (`I2cTransfer`, `SpiExchange`, `TransactionId`)
implement the new IDs, STALE_EPOCH, the commands `0x20`/`0x40` and the
SPI directions and payload.

USB lifecycle events are now separated at `(0,0)`. On a USB reset or
`SET_CONFIGURATION`, the device aborts safely as soon as it sees the
event. After power loss it has no obligations until power returns. A
self-powered detach follows the reset rules if VBUS is sensed and the
suspend rules otherwise. Hosts report a removal as a disconnect with
target state unknown, and confirm an arriving adapter before reapplying
its settings. No code or fixtures depend on this change.

A data report larger than `wMaxPacketSize` is one USB transfer in
several packets at `(0,0)`. Packetization is left to USB and the HID
class; OHBP defines no packet rules, and the device acts only on a
complete report. How firmware handles multi-packet transfers, including
a zero-length packet when `R` is a multiple of the packet size, is
implementation-defined. The baseline stays one 64-byte packet.
Host-backend support for reports larger than a packet is unverified.

The SPI clock no longer has a protocol ceiling at `(0,0)`. The 16-bit
kHz `clock_khz` (SPI INFO bytes 8..9, now reserved) and `actual_hz` are
replaced by one 32-bit `clock_hz` at bytes 12..15. It is written as a
ceiling in Hz and read back as the committed rate. `min_hz` now includes
the execution budget, so the only rejected ceilings are zero and those
below `min_hz`. The SPI vectors, the Python model and the C# `SpiInfo`
follow this change.

SPI INFO bytes 8..9 are now permanently unassigned, so the I²C
`clock_khz` offset never takes a second meaning. Requests that return
STALE_EPOCH or DUPLICATE also become the last completed ID, as the rule
"whatever its status" already implied. Neither change alters an existing
encoding.

The I²C clock now matches SPI at `(0,0)`: one 32-bit `clock_hz` at INFO
bytes 12..15, written exactly (1..1000000 Hz) and read back. I²C bytes
8..9 are reserved, and `std_clocks`, `topology` and `stretch_ms` move to
16, 17 and 18..19, with 20..23 reserved. The `resets` counter is dropped
because `reset_epoch` already counts channel resets, so diagnostics are
`transactions` (24) and `faults` (28) and bytes 32..62 are reserved. The
I²C execution budget now counts START, repeated START and STOP and uses
64-bit arithmetic, and the stretch tolerance is named. The C# codecs
(`I2cInfo`, `SpiInfo`), the shared vectors and the Python models now
implement the current INFO layouts, Feature writes, `min_hz`/`max_hz`
and single-master acquisition, and all pass. These are fakes and
vectors, not hardware evidence.

The single-collection report descriptor has not been tested on Windows
HID, Linux hidraw or macOS IOHIDManager. Freezing 0.1 waits on that
check; see [open questions](open-questions.md).

The latest 0.1 draft makes the end of every data transfer visible. On an
adapter with any report above 64 bytes, no report size may be a multiple
of 64, so 64 becomes 63 there and the maximum is 1023 instead of 1024.
Zero bytes after a report are ignored, and a defined reset-and-flush
sequence recovers from an abandoned Output. This replaces the earlier
draft rule that disabled OUT until a new USB session. Report layouts are
unchanged, and adapters using only 64-byte reports keep their sizes.
Adapters with sizes such as 320, 512 or 1024 must change them. A Python
model covers the framing rules; the Windows gate, USB stacks and hardware
are untested.

The intended first stable release is repository tag `v1.0.0`, after the
protocol is reviewed and frozen. That release will assign wire major/minor
`(1,0)`. Patch-level release numbers are repository metadata and do not alter
wire behavior. Any later wire-compatible or incompatible changes must follow
the major/minor rules in the specification.
