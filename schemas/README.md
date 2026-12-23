# Fixture format

The [seed corpus](../tests/conformance/ohbp-development.json) uses plain JSON
for portability. This is a test interchange convention, not another
protocol definition. The [specification](../spec/openhidbus-protocol.md) takes precedence;
resolve discrepancies before accepting new fixtures.

* `profile`: profile identifier. All `name` values are unique within the file.
  Interface labels are fixture selectors, not wire values.
* `feature_cases`: independent `GET_REPORT` results. Each has
  `interface` (`management`, `management_spi_only`, `management_max`, `i2c` or `i2c1`),
  `report` (hexadecimal, including ID) and `expected` (`accept` or `reject`).
  The fixture declares 64-byte Feature reports: ID 1 on management
  interfaces and ID 3 on I²C interfaces. Negative reports
  are malformed host inputs; do not generate them as valid device reports.
* `cases`: independent channel exchanges on `i2c`, `spi`, `i2c1` or `spi1`,
  each starting idle with no previous ID on that interface.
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
