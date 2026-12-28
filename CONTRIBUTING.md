# Contributing to OpenHIDBus

The most useful early contributions are independent readings of the
[specification](docs/reference/openhidbus-protocol.md), concrete interoperability questions and
[test vectors](tests/conformance/README.md). No board is required.
Follow the [code of conduct](CODE_OF_CONDUCT.md). Report sensitive
issues [privately](SECURITY.md), not in a public issue or pull request.

## Proposing a change

1. For a wire change, open a design discussion in a repository issue.
   Identify the affected specification section, a use case, alternatives and
   impact on existing peers, small controllers and host portability. Use the
   v1 protocol reference for the authoritative wire rules; keep host and
   device implementation guidance in their informative references. Keep these
   references and the conformance plan independent of project-specific
   implementation and architecture details; put project APIs, design
   scenarios, status and test evidence in architecture, implementation or
   run-record documents.
2. Branch from the current default branch. Specify exact bytes, validation,
   failure behaviour and recovery before changing implementations.
   Update affected tests, fixtures and examples alongside the specification.
3. Keep changes focused. Use existing tools where available and justify
   dependencies. Do not commit generated build products, private data or
   proprietary captures.
4. In the PR, describe what changed, what remains planned, compatibility
   impact, checks run and limitations. Include before/after byte examples
   for protocol changes. Record platform and fixture details for hardware
   claims. Flag unresolved questions explicitly.

Run the [hardware-free I²C checks](tests/conformance/README.md) for protocol
changes. They do not replace independent implementation tests. For documentation,
check links and terminology. For fixtures, parse the JSON, independently
calculate lengths, offsets and padding, and walk the expected bus actions
and rejection paths. JSON syntax alone does not establish conformance.

Unless expressly stated otherwise, intentionally submitted contributions
are under [Apache-2.0](LICENSE). Submit only material you have permission
to contribute and retain applicable third-party notices.
