# Contributing to OpenHIDBus with Copilot

## Session write scope

For this session, write or update files only under `docs/reference/`, with
`spec/openhidbus-protocol.md` as the primary specification reference. Do not
modify other files unless the user explicitly expands the write scope.
Do not implement functionality or write executable code during this session;
limit changes to documentation, diagrams and protocol design.

OpenHIDBus defines a proposed vendor-neutral USB HID protocol. Its current
profile supports I²C and SPI master transactions; other interface families
may be proposed for future revisions, but are not part of this profile. It
is not an official USB standard. Distinguish implemented functionality from
planned APIs, target platforms and unverified designs in code, docs and PRs.
Never invent test results, compatibility claims, performance measurements
or hardware validation evidence.

## Contract first

* Read [OHBP](../spec/openhidbus-protocol.md) and the [architecture](../docs/architecture.md)
  first. Follow the [ownership map](../spec/openhidbus-protocol.md#specification-and-ownership)
  and avoid copying normative rules between sections. Specify observable
  changes before coding them. Update the spec,
  relevant conformance vectors, tests and examples in the same change.
  Do not let a library, schema, generator or reference board define the wire.
* Preserve existing encodings, status meanings and transaction boundaries.
  Document compatibility impact, negotiation and migration for revisions.
  Raise ambiguous requirements for review rather than guessing.
* Keep transaction state scoped to each channel report ID on the single
  adapter HID interface. The Device Identity report is a read-only Feature report. Permit
  independent controllers to execute concurrently; serialize operations
  sharing one controller or physical bus.
* Do not add a bus family or repurpose a reserved value without an approved
  specification change, capability definitions, conformance vectors and
  explicit transaction, error and safety semantics.
* Keep bus semantics, codecs, HID framing, OS backends and board drivers
  separate. Never assume a universal 64-byte report, a VID/PID, a particular
  controller, native struct layout or host byte order.

## Implementation expectations

Follow existing formatting and naming. Prefer small explicit interfaces,
bounded state, documented public APIs and language-standard tooling.

* Rust: format with rustfmt, check Clippy, keep core `no_std` compatible,
  prefer safe checked slices and typed `Result`. Justify any unsafe code.
* Python: use PEP 8, typed public APIs, context-managed handles and explicit
  exceptions. Isolate hidapi from codecs and hardware-free tests.
* C#: enable nullable analysis, use idiomatic .NET naming, dispose handles
  and propagate async cancellation without implying bus rollback. Isolate
  HidSharp and optional System.Device adapters.
* C/C++: use fixed-width wire integers, explicit endian conversion,
  caller-owned bounded buffers and checked return values. Keep SDK and
  TinyUSB types out of the dispatcher. Avoid blocking USB callbacks.
* Validate untrusted descriptors, reports, counts, offsets, IDs, reserved
  bits, capabilities and arithmetic before allocation or peripheral access.
  Do not log sensitive payloads by default. Use finite deadlines and release
  resources on every path. Preserve partial progress and unknown completion;
  never retry potentially executed operations implicitly.

## Verification and review

Add focused unit tests for changes and failures. Run applicable shared
[conformance cases](../tests/conformance/README.md) with fakes; keep hardware
tests separately opt-in. Report exact checks run, failures and omissions.
Do not create a toolchain solely to imply validation.

Keep PRs focused. Explain rationale, trade-offs, compatibility and limits,
update status and user documentation, and include reproducible evidence.
Minimise dependencies, justify additions, check provenance and licence
compatibility, and follow ecosystem lockfile conventions where established.
Contribute under Apache-2.0; preserve required notices and attribution.
Follow [security reporting](../SECURITY.md) for sensitive findings.
