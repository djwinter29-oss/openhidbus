# C#/.NET plan

No assemblies yet. Separate span-based [OHBP](../../spec/openhidbus-protocol.md)
codecs from HidSharp enumeration and report I/O. Provide a disposable
session and asynchronous operations with cancellation where supported.
Serialize access until the result is known or the session is invalidated;
cancelling a wait does not roll back a submitted transfer.

Target integration with the established `System.Device.I2c` and
`System.Device.Spi` APIs, plus an optional asynchronous OHBP-specific API.
This is a plan, not a claim to implement every behavior of those abstractions.
The [explicit I²C and SPI signatures, factories, examples and mapping](../../spec/host-api.md)
describe the intended surface.
Preserve combined writes/reads and select boundaries. Reject unrepresentable
settings instead of silently changing speeds or splitting transfers.
Keep raw status and progress accessible in typed errors. Test API mapping,
disposal, cancellation and report sizing with fake streams and run the
[shared vectors](../../tests/conformance/README.md).
