# Contributing to OpenHIDBus with Copilot

## Host implementation scope

This project is beginning host-tool implementation. Implement only the host
language library, its CLI, focused tests, and directly related host
documentation needed for the requested change. Do not modify firmware or
unrelated protocol documents. The default first implementation is the Python
host library followed by the `ohbp` reference CLI, as described in
[`docs/cli.md`](../docs/cli.md); work on another language only when requested.
Treat implementation plans and proposals as targets, not evidence that a
feature exists.

OpenHIDBus defines a vendor-neutral USB HID protocol. The released v1
profile supports I²C and SPI master transactions; other interface families
may be proposed for future revisions, but are not part of this profile. It
is not an official USB standard. Distinguish implemented functionality from
planned APIs, target platforms and unverified designs in code, docs and PRs.
Never invent test results, compatibility claims, performance measurements
or hardware validation evidence.

## Contract first

* Before implementing host behavior, read [OHBP v1](../docs/reference/openhidbus-protocol.md),
  the [host implementation reference](../docs/reference/openhidbus-host.md),
  the [architecture](../docs/architecture.md), and the directly relevant host
  API or CLI proposal. The protocol reference owns wire behavior; the host
  guide owns host handling advice; proposals describe planned APIs and UX.
* Do not let a library, schema, generator, CLI or reference board define or
  silently change the wire. If an implementation task exposes an ambiguity or
  requires observable wire changes, stop and request an approved specification
  change. Update the spec, relevant conformance vectors, tests and examples
  together only when that change is approved.
* Preserve existing encodings, status meanings and transaction boundaries.
  Document compatibility impact, negotiation and migration for revisions.
  Raise ambiguous requirements for review rather than guessing.
* The adapter has one OHBP HID interface. Device Identity is a read-only
  Feature report. Derive channel report IDs from validated Device Identity
  counts, never from enumeration order or USB interface number. Normalize
  backend report-ID prefixes into the canonical OHBP report before protocol
  validation; enforce the v1 report size and ID without assuming that a HID
  library's buffer convention is portable.
* Keep request, sequence and failure state scoped to each channel report ID.
  Demultiplex the shared Input stream correctly. Allow independent controllers
  to execute concurrently, but serialize operations sharing a channel,
  controller or physical bus. Respect exclusive ownership of the whole HID
  interface where required by the OS.
* Do not add a bus family or repurpose a reserved value without an approved
  specification change, capability definitions, conformance vectors and
  explicit transaction, error and safety semantics.
* Keep bus semantics, byte codecs, HID framing, OS backends and CLI concerns
  separate. The CLI calls the host library; it must not duplicate protocol,
  framing, transport, retry or bus-transaction logic. Do not assume a VID/PID,
  a particular controller, native struct layout or host byte order.

## Host safety and behavior

* Validate identity and INFO reports, descriptors, IDs, lengths, reserved
  fields, capabilities, counts and arithmetic before using their values.
  Reject unsupported versions and ambiguous device selection before bus I/O.
  Do not scan peripheral addresses or issue speculative bus probes.
* Check advertised settings and transfer limits before submission. Preserve
  combined I²C transactions and SPI select boundaries; never silently split,
  approximate or round a requested operation or setting.
* Keep one outstanding request per channel and correlate responses by channel,
  sequence, command and target. Handle finite host and backend deadlines
  separately. A timeout, disconnect, invalid response or lost report can mean
  completion is unknown: preserve peer status and partial counts, invalidate
  unsafe session state, and never retry a potentially executed operation
  automatically.
* Treat unsupported API operations and settings as explicit errors before bus
  activity. Keep transport failures, peer status, local validation failures
  and unknown completion distinguishable. Do not imply that cancellation or
  reopening a handle rolls back or resolves an operation.
* Use the narrowest documented recovery boundary. Do not reset a channel or
  adapter implicitly; adapter-wide recovery requires explicit user intent.
  Do not reuse a channel after transport failure until the documented new
  session and stale-traffic conditions are satisfied.
* Do not log bus payloads or target addresses by default. Treat USB identity
  fields as selectors, not authentication; require user selection or trusted
  configuration when identity is ambiguous.

## Implementation expectations

Follow existing formatting and naming. Prefer small explicit interfaces,
bounded state, documented public APIs and language-standard tooling.

* Python: use PEP 8, typed public APIs, context-managed handles and explicit
  exceptions. Keep codecs usable without a native HID dependency; isolate the
  HID backend and compatibility facades. Build the reference CLI on the
  library, with no second protocol or transport implementation.
* Rust: format with rustfmt, check Clippy, keep the protocol core `no_std`
  compatible, prefer safe checked slices and typed `Result`. Justify unsafe
  code.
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

Add focused hardware-free tests for new behavior and failure paths. Run
applicable shared [conformance cases](../tests/conformance/README.md) with
fakes, without requiring a native HID backend for codec tests. Test CLI
parsing, capability errors, output, exit status and absence of implicit retries
through a fake library/device. Keep hardware checks separately opt-in. Report
the exact checks run, failures and omissions; do not create a toolchain solely
to imply validation.

Keep PRs focused. Explain rationale, trade-offs, compatibility and limits,
update status and user documentation, and include reproducible evidence.
Minimise dependencies, justify additions, check provenance and licence
compatibility, and follow ecosystem lockfile conventions where established.
Contribute under Apache-2.0; preserve required notices and attribution.
Follow [security reporting](../SECURITY.md) for sensitive findings.
