# Fixture format

The [seed corpus](../tests/conformance/ohbp-0.1.json) uses plain JSON
for portability. This is a test interchange convention, not another
protocol definition. The [draft](../spec/OHBP-0.1.md) takes precedence;
resolve discrepancies before accepting new fixtures.

* `profile`: draft identifier. `cases`: independent exchanges, each starting
  idle with no previous ID. `name` is unique within the file.
* `request` and `response`: exact core messages as contiguous hexadecimal
  strings, two digits per octet in wire order. Never parse them as integers.
* `bus`: ordered expected controller calls as descriptive strings; empty
  means no calls allowed. The recording controller returns the indicated
  data. The [test plan](../tests/conformance/README.md) defines the device.
* Optional `report_size`, `output` and `input` occur together. Size is a
  decimal byte count including ID in both directions. Arrays contain exact
  reports, including padding, in delivery order.

Future stateful scripts need explicit clock events and expected silence.
Version that format before use; do not encode silence as a successful reply.
