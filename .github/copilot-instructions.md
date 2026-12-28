# OpenHIDBus Copilot Instructions

- Follow the [contribution guidelines](../CONTRIBUTING.md) and existing
  repository patterns. Implement requested changes in the relevant components,
  including host libraries, the CLI, firmware, tests, and documentation.
- Follow the [release policy](../README.md#release-policy): protocol, hosts,
  CLI and firmware release together. Target the current contract; do not add
  backward-compatibility requirements, shims or tests for earlier OpenHIDBus
  releases unless explicitly requested. Preserve current-contract validation
  and separately specified third-party interoperability.
- Put the protocol release tag only at the beginning of the protocol reference.
  Other documentation refers to the current protocol without release labels;
  preserve actual wire identifiers, field values and evidence provenance.
- Read the relevant [protocol](../docs/reference/openhidbus-protocol.md),
  [architecture](../docs/architecture.md), host or device reference, and
  implementation guide before changing behavior. Treat plans and proposals as
  targets, not evidence that a feature exists.
- Before adding code, check whether it is needed, already exists, or can use
  the standard library or an installed dependency. Prefer the smallest
  implementation and avoid unrequested abstractions or dependencies.
- Fix root causes rather than symptoms. Validate untrusted inputs at trust
  boundaries, preserve type safety, and handle errors without hiding failures
  or losing partial progress.
- The protocol reference defines the wire. Preserve encodings, status meanings,
  and transaction boundaries. If behavior is ambiguous or a wire change is
  needed, request an approved specification change; update the specification,
  conformance vectors, tests, and examples together when approved.
- Keep the host, device, and conformance references independent of project
  implementation and architecture details. They may give generic implementation
  guidance and test methods, but project-specific APIs, design scenarios, status
  claims, and test results belong in architecture, implementation, or evidence
  documents. References must not depend on those documents.
- Preserve I²C and SPI transaction boundaries and validate advertised capabilities
  and limits. Never retry a potentially executed operation automatically or
  imply that cancellation rolls it back.
  Follow the documented recovery boundary and do not reset implicitly.
- Apply the [shared host operating policy](../docs/host/architecture.md#normal-operation-and-recovery-guidance)
  across host libraries and applications: use validated current settings
  unless explicitly changed, avoid routine history-difference warnings, and
  report actual failures with appropriate, safety-qualified recovery guidance.
- Keep protocol, bus, transport, backend, and CLI responsibilities separate.
  Derive channel IDs from validated Device Identity and follow the relevant
  host and device references for framing, concurrency, and recovery.
- Add focused tests and run the smallest relevant checks, including applicable
  [conformance cases](../tests/conformance/README.md). Keep hardware checks
  opt-in and distinguish historical vectors from current-contract evidence.
- Add `SPDX-License-Identifier: Apache-2.0` and a copyright notice to new
  project-owned source files using the language's comment syntax. Use
  `Copyright (c) 2026 Ji Dong` for Ji Dong's 2026 work; identify the year
  and copyright holder accurately for other work. Preserve shebangs, encoding
  declarations, and existing third-party notices. Do not insert comments into
  formats that forbid them.
- Update relevant documentation without restricting changes to a particular
  document or component. Report checks, omissions, current-user impacts, and
  limitations accurately; never invent implementation or hardware evidence.
- Do not log bus payloads or target addresses by default. Follow
  [security reporting](../SECURITY.md), preserve third-party notices, and
  contribute under [Apache-2.0](../LICENSE).
