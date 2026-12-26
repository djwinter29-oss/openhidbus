# Development roadmap

Development roadmap; it does not change the released OHBP v1 wire contract.
There are no release dates or compatibility commitments for planned
implementations. The pre-v1 baseline includes seed fixtures with a
[structural schema](../schemas/ohbp-vectors.schema.json) and focused
[hardware-free I²C and SPI checks](../tests/conformance/README.md).

1. **Review the wire contract.** Hand-check the [specification](reference/openhidbus-protocol.md)
   against the [examples](../examples/README.md). Extend vectors through
   discovery, malformed input and timing. Exit when independent reviewers
   can derive identical bytes and bus traces without consulting code.
2. **Build a hardware-free reference path.** Start with a bounded codec,
   fake report channel and recording bus. Run positive and negative vectors
   in CI. Demonstrate that invalid and incomplete requests never reach a bus.
3. **Build the Python host path.** Implement the Python host library and
   cross-platform HID backend, then add the reference CLI on top of that
   library. Test both against fake transport and bus implementations.
4. **Check interoperability.** Implement independent Rust and .NET library
   paths and require every implementation to pass the same corpus. Exercise
   cancellation, ownership and the shared CLI contract if more front ends
   are added.
5. **Bring up reference hardware.** Bind the dispatcher to Pico SDK and
   TinyUSB. Capture real I²C and SPI traces on each board claimed; compare
   baseline and alternate report sizes on the target host matrix.
6. **Review for a candidate revision.** Publish reproducible results,
   outstanding limitations and migration notes. Resolve or explicitly
   defer the [open questions](open-questions.md)
   before declaring a stable release. No automatic release promotion.
