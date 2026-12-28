# C#/.NET host

> The codec and shared vectors describe the earlier 0.1-era design; they have
> not been validated against released OHBP v1.

## Implemented: protocol codec

`src/OpenHidBus.Protocol` (net10.0, nullable enabled, no dependencies) is
a hardware-free [OHBP](../../docs/reference/openhidbus-protocol.md) codec, written
from the specification text rather than from the Python test models. It
parses and checks Device Identity, I²C INFO and SPI INFO, decides which
INFO writes a device accepts, evaluates I²C and SPI data requests in the
specified validation order, builds error responses and validates device
responses on the host side. It has no HID, OS or hardware access.

`tests/OpenHidBus.Protocol.Tests` runs every case in the
[shared vectors](../../tests/conformance/ohbp-development.json) plus
mutated responses. From this directory:

```sh
dotnet test OpenHidBus.slnx
```

The codec has the same author as the vectors, so it shows that the
specification can be implemented a second time and agree with them; it is
not an independent third-party review.

## Planned

Separate span-based codecs from HidSharp enumeration and report I/O. Provide a disposable
session and asynchronous operations with cancellation where supported.
Serialize access until the result is known or the session is invalidated;
cancelling a wait does not roll back a submitted transfer.
The user must prevent other software, including WebHID clients, from accessing
the same interface while it is in use. OS permissions or exclusive opens may
help where supported; the library cannot control independent HID clients.

Target integration with the established `System.Device.I2c` and
`System.Device.Spi` APIs, plus an optional asynchronous OHBP-specific API.
This is a plan, not a claim to implement every behavior of those abstractions.
The [I²C and SPI API mapping](../../docs/host/architecture.md#proposed-language-api-mapping)
summarizes the intended surface.
Preserve combined writes/reads and select boundaries. Reject unrepresentable
settings instead of silently changing speeds or splitting transfers.
Keep raw status and progress accessible in typed errors. Test API mapping,
disposal, cancellation and report sizing with fake streams and run the
[shared vectors](../../tests/conformance/README.md).
