# Rust plan

> This plan predates released OHBP v1 and has not been reviewed against its
> wire contract.

No crates published here. Plan three boundaries around the [specification](../../docs/reference/openhidbus-protocol.md):

* A `no_std` protocol crate: checked slice codecs and framing state using
  caller-owned storage, no required allocator, OS or USB dependency.
* A `std` host crate: cross-platform HID backend behind a testable report
  interface, an adapter reader that demultiplexes Input reports by report
  ID, one shared session per adapter, per-channel serialization and typed
  errors retaining peer details.
  Its primary host API is OpenHIDBus-native and uses typed I²C/SPI settings,
  mutable device handles and `Result`; see the
  [API mapping](../../docs/host/architecture.md#proposed-language-api-mapping).
* An embedded dispatcher using the same codec with abstract bus drivers,
  independent of the C reference board.

The user must prevent other software, including WebHID clients, from accessing
the same interface while it is in use. OS permissions or exclusive opens may
help where supported; the library cannot control independent HID clients.

Optional `embedded-hal` 1.0 adapters may be added when whole transactions
are representable; they are not the primary host API. The SPI `SpiDevice`
adapter is deferred until its failure-time behavior is validated against the
[shared architecture](../../docs/host/architecture.md#spi-api). Reject unsupported
operation sequences, delays or select lifetimes before I/O; never emulate them
by silently splitting transfers. Test with a no-std build, fake buses and the
[shared vectors](../../tests/conformance/README.md).
