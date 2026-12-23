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

The intended first stable release is repository tag `v1.0.0`, after the
protocol is reviewed and frozen. That release will assign wire major/minor
`(1,0)`. Patch-level release numbers are repository metadata and do not alter
wire behavior. Any later wire-compatible or incompatible changes must follow
the major/minor rules in the specification.
