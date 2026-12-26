# Extending OHBP

> Historical extension guidance for the pre-v1 design. It does not allocate
> values or authorize extensions to released v1.

This guide is informative. The normative allocation rules are in
[Extending OHBP](reference/openhidbus-protocol.md); if this
guide appears to conflict with them, the specification wins.

A new bus family needs an approved specification change before any
binding ships. A proposal should work through these steps:

1. Assign a bus type, a 32-ID report block aligned to `0x20` from the
   unassigned `0x60..0xFF`, and command codes from the same range (below
   `0xf0`). A block holds at most 16 channels as Feature/data pairs;
   more channels require an explicit future revision, not overflow into
   another block. Specify the family as its own chapter of the protocol, like
   the [I²C](reference/openhidbus-protocol.md) and
   [SPI](reference/openhidbus-protocol.md) ones. Assign a count in the Device Identity report's reserved
   bytes, and its version rules, before declaring any new report ID.
   Retain the shared interface, the Feature INFO report with controller
   state and [channel reset](reference/openhidbus-protocol.md), the flat
   [data report](reference/openhidbus-protocol.md) with `id` and `cmd`, channel ownership and
   correlation. Do not repurpose existing report IDs or feature bits.
2. Define the smallest complete operation with observable start and end
   conditions. For example, a proposed 1-Wire operation could encompass
   reset, presence detection and data slots, not one USB request per edge.
   Keep timing-critical work on the controller.
3. Specify a bounded INFO layout, mandatory baseline, optional features,
   units, limits and invalid combinations. Do not invent chip selects or
   clocks for a family that has neither. Define how older profiles
   see the channel; unknown report IDs MUST NOT be used as I²C or SPI.
4. Specify electrical idle levels, ownership, timeouts, abort, partial
   effects, reset and any explicit user authorization. If a family
   requires persistent state, unsolicited events or streaming, define that
   lifecycle in a separate reviewed profile rather than weakening
   single-request rules.
5. Supply byte-exact discovery, success, boundary and rejection vectors,
   expected bus traces and recovery tests. Demonstrate that existing
   channels and older profiles retain their behaviour.
