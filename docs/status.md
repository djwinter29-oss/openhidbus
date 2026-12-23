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
separate CAPS/SPEED queries. Commands `0x02` and `0x03` are unassigned.
Update both peers and fixtures together: validate the whole INFO table,
use `bus_type` and `channel_id`, and check fixed per-select polarity
instead of the old SPI feature bit 1. Do not fall back on a length guess.
Firmware versions such as 1.2.3 are independent of protocol and package
releases.

Logical page `0x00` uses a read-only 64-byte HID Feature report instead of
the former ADAPTER_INFO command. I²C pages `0x10..0x1F` and SPI pages
`0x30..0x3F` map to USB interface numbers in that report. Per-channel INFO
remains required after resolving the mapping and does not repeat adapter
identity or firmware version. Update both peers and fixtures together; the
`(0,0)` marker does not distinguish these discovery changes.

I²C now uses one `I2C_TRANSFER` command instead of the three former
opcodes, plus an interface-local `I2C_SYNC` recovery handshake. The new
encoding is incompatible with earlier drafts. Do not fall back to an older
transfer command. SPI transfers and recovery are unchanged.

The intended first stable release is repository tag `v1.0.0`, after the
protocol is reviewed and frozen. That release will assign wire major/minor
`(1,0)`. Patch-level release numbers are repository metadata and do not alter
wire behavior. Any later wire-compatible or incompatible changes must follow
the major/minor rules in the specification.
