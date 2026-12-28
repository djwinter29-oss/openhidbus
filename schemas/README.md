# Fixture format

> The schema and seed corpus describe a historical design; they are not
> conformance artifacts for the current protocol.

The [seed corpus](../tests/conformance/ohbp-development.json) uses plain JSON
for portability. This is a historical test interchange convention, not another
protocol definition. The [specification](../docs/reference/openhidbus-protocol.md)
defines the current wire contract; do not treat historical fixtures as current
requirements.
[`ohbp-vectors.schema.json`](ohbp-vectors.schema.json) (JSON Schema 2020-12)
checks the structure only; it cannot check wire semantics.

* `profile`: profile identifier. All `name` values are unique within the file.
  `fixture` labels are test selectors, not wire values.
* `feature_cases`: independent `GET_REPORT` results. Each has
  `fixture` (`adapter`, `adapter_spi_only`, `adapter_max`, `i2c`, `i2c1`,
  `spi` or `spi1`), `report` (hexadecimal, including ID) and `expected`
  (`accept` or `reject`). Fixtures declare 64-byte Feature reports: ID `0x01`
  for the Device Identity report, `0x20`/`0x22` for I²C INFO on `i2c`/`i2c1`
  and `0x40`/`0x42` for SPI INFO on `spi`/`spi1`. Optional `newer_minor: true`
  describes a historical model that ignored fields defined later. It does not
  describe the current protocol or impose backward-compatibility requirements.
  Negative reports are malformed host inputs; do not generate them as valid
  device reports.
* `feature_writes`: independent Feature `SET_REPORT` data for a channel
  reset or clock write. Each has `fixture` (`i2c`, `i2c1`,
  `spi` or `spi1`), optional `info` naming the starting `feature_cases`
  entry, `report` (64 bytes, hexadecimal, including ID) and `expected`
  (`accept` or `reject`); a device stalls rejected writes and changes nothing.
* `i2c_cases` and `spi_cases`: independent exchanges on `i2c`/`i2c1` (data
  reports `0x21`/`0x23`) or `spi`/`spi1` (`0x41`/`0x43`), each starting
  Idle after a completed channel reset with no previous ID. `output` and
  `input` are exact 64-byte data reports including the report ID; `input`
  is `null` when the device sends no response. Optional `info` names the
  `feature_cases` entry describing the channel's starting INFO instead of
  the fixture default. Optional `last_id` is the whole ID of the channel's
  previous request, `seq + 256 * epoch` as an integer, for DUPLICATE
  vectors.
* Hexadecimal strings are contiguous, two lowercase digits per octet in
  wire order. Never parse them as integers.
* `bus`: ordered expected controller calls as descriptive strings; empty
  means no calls allowed. The recording controller returns the indicated
  data. The [test plan](../tests/conformance/README.md) defines the device.

Future stateful scripts need explicit clock events and expected silence.
Version that format before use; do not encode silence as a successful reply.
