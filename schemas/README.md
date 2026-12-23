# Fixture format

The [seed corpus](../tests/conformance/ohbp-development.json) uses plain JSON
for portability. This is a test interchange convention, not another
protocol definition. The [specification](../spec/openhidbus-protocol.md) takes precedence;
resolve discrepancies before accepting new fixtures.

* `profile`: profile identifier. Optional `interface` selects the I²C or SPI
  controller interface. `cases` are independent exchanges, each starting
  idle with no previous ID on that interface. `name` is unique within the file.
* `request` and `response`: exact core messages as contiguous hexadecimal
  strings, two digits per octet in wire order. Never parse them as integers.
* `bus`: ordered expected controller calls as descriptive strings; empty
  means no calls allowed. The recording controller returns the indicated
  data. The [test plan](../tests/conformance/README.md) defines the device.
* Optional `report_sizes`, `output` and `input` occur together.
  `report_sizes.output` and `.input` are decimal byte counts including the
  respective report ID; they may differ. Arrays contain exact reports,
  including padding, in delivery order.

Future stateful scripts need explicit clock events and expected silence.
Version that format before use; do not encode silence as a successful reply.
