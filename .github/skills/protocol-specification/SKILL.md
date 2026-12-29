---
name: protocol-specification
description: Write, revise, or review interoperable protocol specifications. Use when defining wire formats, messages, state machines, transport behavior, compatibility, conformance, or protocol recovery.
---

# Writing protocol specifications

Produce a clear, testable contract between independent implementations. Define
what peers send, receive, observe, and can rely on; do not prescribe how they
are built unless that is essential for interoperability or safety.

## Establish the contract

1. Identify the requested scope, audience, transport, peers, authoritative
   specification, existing version, and whether the work is a proposal or an
   approved revision. Read the relevant specification and architecture first.
2. Locate the ownership of each rule, existing vectors, examples, tests, and
   implementation references. Keep one normative source for each rule; link
   to it rather than creating conflicting copies.
3. Inventory the behavior affected by the request. Preserve existing wire
   values and observable semantics unless the user approves a change.
   Identify effects on current users and supported integrations before
   proposing one; do not require backward compatibility with earlier
   OpenHIDBus releases.
4. If an interoperability, safety, or behavior decision is unresolved, present
   the alternatives and ask for a decision. Do not invent allocations,
   capabilities, guarantees, or evidence.

## Decide what belongs in the specification

Include a requirement when independent peers must agree on it or when it
defines an observable guarantee, failure, or safety boundary. This includes
observable timing, ordering, state, and recovery requirements.

Place algorithms, buffer management, scheduling, threads, drivers, APIs,
logging, retry policy, and platform-specific techniques in informative host or
device guidance unless a particular choice is essential to the contract.
Describe outcomes rather than internal mechanisms. Do not weaken an existing
normative guarantee merely to make the document shorter: retain it, or identify
the intended impact and obtain approval before changing it.
When condensing or moving text, compare the affected normative behavior before
and after, including conditions, limits, state transitions, and failure
handling. Resolve unintended changes; flag intended changes for approval.

Distinguish normative requirements from examples, rationale, and suggestions.
Use MUST, MUST NOT, SHOULD, SHOULD NOT, and MAY consistently with the
document's stated convention. Avoid implicit requirements in examples or
informative guidance.

## Define the protocol

Cover the following where applicable; omit sections that do not apply rather
than inventing rules:

- **Scope and terminology:** purpose, actors, layers, supported operations,
  explicit exclusions, and precise definitions for messages, frames, requests,
  responses, sessions, and transactions.
- **Transport and discovery:** bindings, addressing and identification,
  directions, endpoint or channel mapping, report or packet sizing, discovery,
  capabilities, and required versus optional features.
- **Encoding and allocation:** byte order, integer widths, bit numbering,
  alignment, units, reserved fields and values, and numeric allocations. Give
  field offsets, lengths, allowed values, and meanings in tables. Define
  variable lengths, padding, minimums, maximums, and overflow behavior.
- **Framing and messages:** boundaries, fragmentation and reassembly,
  ordering, interleaving, correlation, response matching, and behavior for
  incomplete, malformed, oversized, duplicate, or unexpected input. When
  multiple errors can apply, define precedence or permitted outcomes where
  needed for interoperability.
- **Operations:** request and response layouts, parameters, preconditions,
  results, and exact observable effects. Specify read, write, combined, or
  duplex behavior separately when their transaction boundaries differ.
- **State and concurrency:** state scope, initial state, transitions, ownership,
  ordering, independent operations, shared resources, and what happens while
  busy. Define when operations begin and end and what survives a reset,
  disconnect, suspend, or restart.
- **Errors and recovery:** status values and applicability, partial progress,
  safe states, deadlines and units, failure precedence, transport failures, and
  recovery boundaries. Distinguish not executed, completed, failed after
  execution began, and completion unknown. Never imply that a lost response
  proves failure or that replay is safe.
- **Identification and extension:** reserved-value handling, feature
  discovery, wire identifiers and behavior for unsupported capabilities or
  identifiers. Do not claim interoperability without evidence or add
  backward-compatibility requirements for earlier OpenHIDBus releases.
- **Security and safety:** trust boundaries, untrusted-input validation,
  resource limits, access to physical effects, privacy, and limits of identity
  or authentication. Refer to established security mechanisms where needed;
  do not invent cryptographic schemes.

Use plain, precise language. State who acts, under what conditions, and what
the peer observes. Define each term once, avoid ambiguous words such as
“usually” or “appropriate” in normative rules, and keep tables and examples
consistent with the prose. Aim for concise prose without omitting edge cases
that change interoperable behavior.

Write for human readers as well as implementers. Prefer active voice, familiar
words, and short sentences that name the actor and outcome early. Avoid opaque
negation patterns such as “X is not Y” when a direct description is clearer.
Keep `MUST NOT` where the protocol requires a prohibition; state who must
refrain from what action and, when useful, what happens instead.

## Verify and deliver

- Check layouts and arithmetic: offsets, lengths, endianness, bit ranges,
  representable values, maximum messages, and timing units. Check that state,
  status, validation, and recovery rules agree across sections, and that
  diagrams and captions match the contract.
- Walk through normal and boundary cases, including zero and maximum lengths,
  malformed input, concurrent operations, partial progress, lost responses,
  reset and session changes, and unsupported features. Distinguish a protocol
  guarantee from an assumption about a particular backend.
- Synchronize directly affected examples, conformance vectors, tests, and
  companion references within the authorized write scope. If they cannot be
  updated, state the gap; do not represent descriptive scenarios as executed
  tests.
- Run the smallest applicable documentation, vector, or test checks. Report
  exact checks and results, unverified assumptions, remaining decisions, and
  effects on current users and integrations. Never fabricate interoperability, timing, hardware, or
  test evidence.
- For a review request, stay read-only unless asked to edit. Prioritize
  actionable findings by severity, cite the affected text, explain the
  interoperability impact, and distinguish defects from validation gaps. If a
  score is requested, use a scorecard that sums correctly, separate
  specification quality from test evidence, and explain the readiness verdict.

## OpenHIDBus context

When working in OpenHIDBus, use `docs/reference/openhidbus-protocol.md` as the
governing contract and read `docs/design/architecture.md` and the release policy in
`README.md`. Protocol, hosts and devices release together; target the current
contract without requiring backward compatibility or checks against earlier
OpenHIDBus releases. Place the protocol release tag only at the beginning of
the protocol reference; do not use release labels in companion documentation.
Keep actual wire identifiers and validation rules. Historical implementation
material and vectors are not evidence for the current contract. Keep each wire
rule in the protocol reference.
The host and device references derive generic implementation guidance from that
contract and remain informative; they must not redefine wire behavior or depend
on project-specific implementation or architecture documents.

The conformance reference is an informative verification map across the
protocol, host, and device references. It maps requirements to scenarios and
explains how to construct and report evidence; it does not define protocol
behavior or establish results merely by listing tests. Keep protocol scenario
IDs and generic test methods in the conformance reference. Put project-specific
APIs, design scenarios, implementation status and actual platform- or
board-specific evidence in architecture, implementation or run-record
documents, not in the protocol or its companion references. The companion
references must not depend on those documents. Have the conformance reference
link to the requirements it verifies, and resolve any conflict in favor of the
protocol contract.

Do not silently promote proposal-specific values into the current protocol.

Respect the approved revision's channel, report, transaction, capability,
error, and safety semantics. Do not introduce a bus family or repurpose a
reserved value without an approved specification change and corresponding
conformance coverage. Place host and device implementation guidance in their
respective informative references, not in the wire contract.
