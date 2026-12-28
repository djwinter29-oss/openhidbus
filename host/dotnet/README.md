# C#/.NET host (pre-alpha)

The host provides read-only HID candidate discovery and a Feature-only session.
The device-information CLI uses a Linux x64/arm64 hidraw reader; other platforms
do not yet support it. I²C/SPI bus operations, channel Output, reset, and
`System.Device` adapters are not implemented. Do not use the historical codec
for OHBP v1.

## Implemented

- `OpenHidBus.Protocol.V1` decodes Device Identity and I²C/SPI INFO, encodes
  I²C transfers, SPI exchanges and channel controls, validates their responses,
  and fragments and reassembles channel messages. It is not a complete host.
- `OpenHidBus.Host` owns a Feature-only session using an injected report
  reader. It exposes sequential aggregate and individual channel INFO
  snapshots, reports invalid channel INFO, and
  invalidates the session when a valid snapshot reports a different session ID.
- An internal tracked channel dispatcher is tested with a fake backend. It is
  not connected to HidSharp or available for device I/O. It conservatively
  permits one request at a time and quarantines the session after uncertain
  traffic; it uses the total-wait limit, not a suspend-adjusted response
  deadline. Its monotonic clock's behavior during system sleep is
  platform-dependent. Internal I²C and SPI preparation components are also
  tested against the fake backend; they are not public bus APIs. The SPI
  component currently rejects external-select coordination.
- `OpenHidBus.HidSharp` provides read-only HID candidate discovery and Linux
  hidraw Feature access. The CLI provides `device list` and `device info`.

Feature reads do not send channel Output or reset the adapter. A matching
session ID, a path or a successful discovery does not prove that earlier
traffic is absent or authenticate the device. The user must prevent other
software, including WebHID clients, from accessing the interface while it is
in use. The synchronous native calls may block; the session does not
promise a cancellable or bounded native call.

From this directory, list paths as JSON strings or inspect one adapter:

```sh
dotnet run --project src/OpenHidBus.Cli -- device list
dotnet run --project src/OpenHidBus.Cli -- device info
dotnet run --project src/OpenHidBus.Cli -- device info --device 'PATH'
```

Use `-h` or `--help` to display the available commands without opening a device.

Omit `--device` only for one candidate. Pass the literal path, not its JSON
quotes or escape sequences. Listing checks the OHBP application usage and Identity report declaration.
On open, report declarations are checked against the parsed Identity; USB
interface and endpoint descriptors and physical board identity are not checked.
If a descriptor cannot be inspected, discovery fails rather than silently
excluding a possible candidate. HidSharp's `GetFeature` does not expose the returned byte count;
the Linux reader instead uses hidraw to check the count and report ID. It
revalidates the opened report descriptor against the discovered candidate.
The HID integration and CLI have not been tested with hardware or established
across operating systems.

## Validation and historical codec

From this directory:

```sh
dotnet build OpenHidBus.slnx
dotnet test OpenHidBus.slnx
```

The v1 tests use the shared Identity, INFO and transfer vectors and fake report readers.
They are not complete v1 conformance or HID/hardware evidence. The original
`OpenHidBus.Protocol` types outside the `V1` namespace and their tests target
the [historical 0.1-era vectors](../../tests/conformance/ohbp-development.json).
Those tests are not evidence of v1 compatibility.

## Planned

Complete USB interface and endpoint descriptor checks;
then implement the session's tracked channel I/O, explicit history and
recovery policies, and I²C/SPI channels. Provide asynchronous operations with
cancellation where supported.
Serialize access until the result is known or the session is invalidated;
cancelling a wait does not roll back a submitted transfer.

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
