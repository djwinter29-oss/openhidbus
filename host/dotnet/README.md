# C#/.NET host (pre-alpha)

The [shared host operating policy](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
uses validated current settings unless a change is requested and treats
ordinary setting differences as normal. Applications should present actual
faults and safety-qualified recovery options; hosts do not automatically
retry operations or reset. The availability and limitations below still apply.

The bundled HID integration provides read-only candidate discovery and Feature
access. The device-information CLI uses a Linux x64/arm64 hidraw reader; other
platforms do not yet support it. Experimental I²C/SPI APIs require a
caller-supplied backend and explicitly unverified history; the bundled backend
cannot perform bus I/O. `System.Device` adapters are not implemented. Do not
use the historical codec for the current OHBP protocol.

## Implemented

- The current [protocol codec](src/OpenHidBus.Protocol/) decodes Device Identity and I²C/SPI INFO, encodes
  I²C transfers, SPI exchanges and channel controls, validates their responses,
  and fragments and reassembles channel messages. It is not a complete host.
- `OpenHidBus.Host` owns an injected report reader and exposes sequential
  aggregate and individual channel INFO snapshots. It reports invalid channel
  INFO and invalidates the session on a different session ID. An application
  may supply an `IHostBackend` and explicitly call `EnableUnverifiedBusIo()`
  to obtain I²C and SPI handles. No production channel backend is included.
  The backend must satisfy the interface's USB validation, interrupt delivery,
  ordering, error and lifecycle contract; declaring it does not prove that it
  does. A successful-looking response may belong to earlier traffic.
  I²C operations without a rate use the current validated channel clock. SPI
  exchange requests with a null configuration or clock ceiling use the current
  validated settings or clock, respectively. Explicit values prepare those
  settings for the operation. Current SPI settings that conflict with the
  trusted board mask or require external selection are rejected.
- The tracked dispatcher permits one request at a time and quarantines the
  session after uncertain traffic. Its total-wait allowance includes maximum
  request and response frame polling time, an unmeasured 100 ms scheduling
  allowance, and 30 seconds; system-sleep clock behavior is platform-dependent.
  Channel reset is unavailable with unverified history. SPI requires a trusted
  board-wide polarity mask and an explicit declaration that there are no
  external selects; external-select coordination is not implemented.
- `OpenHidBus.HidSharp` provides read-only HID candidate discovery and Linux
  hidraw Feature access. The CLI provides `device list` and `device info`.

Feature reads and opening a session do not send channel Output or reset the
adapter. Enabling unverified I/O also sends no Output or reset, but subsequent
channel operations can have physical effects. A matching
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
On the bundled read-only path, report declarations are checked against the
parsed Identity; USB interface and endpoint descriptors and physical board
identity are not checked.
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

Tests for the current codec use the shared Identity, INFO and transfer vectors
and fake report readers. They are not complete conformance or HID/hardware
evidence. The original `OpenHidBus.Protocol` types and their tests target
the [historical vectors](../../tests/conformance/ohbp-development.json).
Those tests are not evidence for the current protocol.

## Planned

Implement a real channel backend with USB interface and endpoint checks;
then implement verified history and recovery policies. Provide asynchronous
operations with cancellation where supported.
Serialize access until the result is known or the session is invalidated;
cancelling a wait does not roll back a submitted transfer.

Target integration with the established `System.Device.I2c` and
`System.Device.Spi` APIs, plus an optional asynchronous OHBP-specific API.
This is a plan, not a claim to implement every behavior of those abstractions.
The [I²C and SPI API mapping](../api-profiles.md)
summarizes the intended surface.
The proposed SPI profile treats `ClockFrequency` as a nominal ceiling; the
adapter may select a lower rate. Its `System.Device.Gpio` version is a test
target, not an installed dependency or a compatibility claim.
Preserve combined writes/reads and select boundaries. Reject unrepresentable
settings instead of silently changing speeds or splitting transfers.
Keep raw status and progress accessible in typed errors. Test API mapping,
disposal, cancellation and report sizing with fake streams and run the
[shared vectors](../../tests/conformance/README.md).
