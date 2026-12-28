---
name: architecture-writing-review
description: Write, revise, or review software and system architecture documents. Use for architecture design, documentation, senior reviews, scorecards, or improvement plans.
---

# Writing and reviewing architecture

Produce an architecture that helps its intended readers understand the system,
make decisions and implement or evaluate the design. Keep the document concise
without losing important behavior, constraints, safety boundaries or trade-offs.

For OpenHIDBus, follow the repository's coordinated, forward-only release
policy in `README.md`. Do not require backward compatibility or checks against
earlier project releases. Refer to the current protocol without a release
label outside the protocol reference; retain actual wire identifiers and
distinguish historical test evidence. Separately assess any stated compatibility
with third-party APIs and supported platforms.

## Establish context

1. Identify the requested scope, audience and purpose. Determine whether the
   document describes an existing system, a proposed target or a transition.
2. Read the relevant architecture, specifications, implementation and tests
   as needed. Identify the authoritative source for each contract and the
   boundaries between architecture, reference material and implementation.
3. Separate observed behavior, verified evidence, assumptions, proposals and
   unresolved decisions. Plans and examples do not prove implementation.
4. Identify constraints and decisions that affect users or dependent systems.
   Ask for a decision when reasonable alternatives have materially different
   behavior, safety, compatibility or scope; do not invent requirements.

## Write or revise

- Start with purpose, scope, status and the system context. Describe the
  significant components, responsibilities, dependencies, trust boundaries
  and flows needed to understand the design.
- Explain important decisions and their trade-offs, including relevant
  alternatives and limitations. Do not prescribe internal structure where
  the boundary or outcome is what matters.
- Cover applicable lifecycle, state, concurrency, failures, recovery,
  observability, security, privacy, performance and deployment concerns.
  Include only the topics that matter to the system and requested scope.
- For in-scope APIs and command-line interfaces, retain a short overview of
  their intended surface and usage. Distinguish existing interfaces from
  project-specific extensions, unsupported behavior and proposed features;
  link to the authoritative API or CLI reference for details.
- Give each rule one authoritative home. Link to specifications and other
  references rather than copying their detailed contracts. Do not introduce
  architecture- or implementation-specific dependencies into documents that
  are meant to be independent of them.
- When shortening or moving material, compare the affected behavior before
  and after, including conditions, limits, ownership, failure handling and
  recovery. Preserve existing guarantees or flag an intended change for
  approval. Update directly affected links, examples and companion documents.
- Use direct, natural language, consistent terminology and useful headings.
  Prefer a small diagram or table only when it clarifies a relationship.
  Label examples and targets so readers cannot mistake them for evidence.

## Review

Stay read-only unless the user asks for changes. Assess the actual requested
scope against its governing sources and, where relevant, the implementation.
Consider:

- correctness, internal consistency and ownership of requirements;
- component boundaries, data and control flow, lifecycle and concurrency;
- trust, safety, failure modes, partial progress and recovery;
- API and CLI contracts, stated third-party interoperability and limitations;
- implementation status, testability and the quality of supporting evidence;
- readability, duplication and whether the detail fits the audience.

Report actionable findings in severity order. For each, cite the affected
location, explain the concrete condition and impact, and recommend a bounded
improvement. Distinguish demonstrated defects from ambiguities, assumptions
and missing validation. Avoid speculative findings and do not claim a test,
platform, implementation or hardware result without evidence.

If a score is requested, explain its scope and use a scorecard that sums to
100. Adapt the categories to the architecture; assess design quality
separately from implementation and test evidence. Explain the readiness
verdict and what prevents a higher score. Do not imply that a numeric score
proves correctness or conformance.

If an improvement plan is requested, prioritize the findings by impact and
dependency. Give each step a concrete outcome and a way to verify it. Separate
documentation decisions from implementation and validation work, and identify
decisions requiring approval rather than inventing timelines or commitments.

## Verify and deliver

- Check changed links, terminology, diagrams and examples with the smallest
  applicable documentation checks. Walk through representative normal,
  boundary and failure scenarios when behavior is affected.
- Compare claims about compatibility or implementation with authoritative
  references and available evidence. Describe what was checked, what was not
  checked and any remaining uncertainty.
- For writing tasks, summarize the changes and their impact. For reviews,
  present findings first, then any requested score and improvement plan.
  Report checks accurately; never treat a plan as an executed test.
