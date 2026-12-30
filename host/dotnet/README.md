# C#/.NET host

The [shared host operating policy](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
uses validated current settings unless a change is requested and treats
ordinary setting differences as normal. Applications should present actual
faults and safety-qualified recovery options; hosts do not automatically
retry operations or reset. The availability and limitations below still apply.

The solution has a core library and a CLI, with a matching test project for
each. The core library contains the protocol, host and HID integration under
their existing namespaces; it depends on HidSharp.

The bundled HID integration provides read-only candidate discovery and Feature
access. The device-information CLI uses a Linux x64/arm64 hidraw reader; other
platforms do not yet support it. Experimental I²C/SPI APIs run over the
bundled Linux HID report backend or a caller-supplied backend. The HID report
backend has not been tested with hardware. `System.Device` adapters are not
implemented. Do not use the historical codec for the current OHBP protocol.

## Implemented

- The current [protocol codec](OpenHidBus.Core/Protocol/) decodes Device Identity and I²C/SPI INFO, encodes
  I²C transfers, SPI exchanges and channel controls, validates their responses,
  and fragments and reassembles channel messages. It is not a complete host.
- `OpenHidBus.Host` owns an injected report reader and exposes sequential
  aggregate and individual channel INFO snapshots. It reports invalid channel
  INFO and invalidates the session on a different session ID or unexpected
  clock-not-set state after observing a ready clock. A validated reboot
  observation stops writes on the old handle even if a later status is Ready.
  An application
  may supply an `IHostBackend`, or open `HidSession.Open(path)`,
  and explicitly call `EnableUnverifiedBusIo()` to obtain I²C and SPI handles.
  The backend must satisfy the interface's report delivery, ordering, error
  and lifecycle contract; declaring it does not prove that it
  does. A successful-looking response may belong to earlier traffic.
  I²C operations use the current validated clock unless a different rate is
  requested or the channel is in its initial clock-not-set state. SPI exchange
  requests with a null configuration or ceiling use the current validated
  settings or clock. An explicit SPI ceiling reuses a clock only if a confirmed
  command for that ceiling still describes the current channel clock. SPI
  settings that conflict with the board mask or require external selection are
  rejected. If dependent bus work fails after settings were committed,
  `ChannelPreparationException` preserves the known control results and the
  original failure.
- The tracked dispatcher permits one request at a time. Attributable Input
  faults quarantine only the affected channel when its Output is settled;
  shared faults and uncertain Output can quarantine the entire session.
  Backends that do not declare Input ordered with Output submission refuse
  multi-frame requests before any Output.
  Its total-wait allowance includes a fixed, unmeasured 10 ms per request and
  response frame, an unmeasured 100 ms scheduling allowance, and 30 seconds; system-sleep clock behavior is platform-dependent.
  On Linux the allowance is measured with `CLOCK_BOOTTIME`, and growth of
  its difference from `CLOCK_MONOTONIC` marks an observed system resume.
  After a resume, Output not yet handed off waits for fresh Identity, INFO and
  status; a session change or reboot invalidates the session. Other platforms
  use the stopwatch and do not observe suspend.
  Channel reset is unavailable with unverified history. SPI requires a trusted
  board-wide polarity mask and an explicit declaration that there are no
  external selects; external-select coordination is not implemented.
- `HostSession.RequestSystemReset` requires a `SystemResetAuthorization`
  asserting that no earlier reset write can arrive and that board-wide reset is
  safe. It refuses while a channel request is in progress or the adapter is
  already rebooting, fences channel Output, writes once and never repeats the
  write. The returned `SystemResetOutcome` distinguishes acceptance from
  unknown acceptance and records whether removal of the old interface was
  observed; the session is closed either way. On a newly opened session,
  `EnableBusIoAfterSystemReset(outcome)` enables I/O with verified history
  only if acceptance and removal were observed, the session was opened after
  removal, Identity matches apart from a changed session ID, status is Ready
  and every valid channel is in its initial clock-not-set state. The outcome
  can be used once. This enables channel reset; identity is not authenticated.
- Feature and management calls run on one reserved worker with an independent
  deadline (3 seconds per call and the 10-second discovery budget). A late
  call keeps the worker and its handle, later calls are rejected rather than
  queued, and the reader is disposed only after the late call returns.
- `OpenHidBus.HidSharp` provides read-only HID candidate discovery and Linux
  hidraw Feature access. The CLI provides `device list` and `device info`.
- `HidSession.Open(path)` opens one discovered candidate (the path printed by
  `device list`) on Linux x64/arm64 through a HidSharp stream and a hidraw
  Feature reader; `HidSession.Open(HidDevice)` takes a HidSharp device. The
  backend is a thin HID wrapper: it uses only interrupt Output writes, Input
  reads, counted Feature reads and a Feature write for System Reset. It does
  not use usbfs, read sysfs, detach drivers, clear halts or issue USB resets,
  and it cannot check USB interface or endpoint descriptors; it checks that the
  declared Input, Output and Feature reports are 64 bytes. One reader thread
  delivers Input in arrival order; one Output write may be unresolved at a
  time. Input is not ordered with Output submission, so only single-frame
  requests are admitted. An invalid Input length, read error or disconnect
  fails the whole interface. If the application falls more than the kernel
  hidraw buffer behind, Input can be lost without notice; the session then
  reports a mismatch or timeout rather than a result.
- `HidSession.OpenAfterSystemReset(outcome, priorPath, timeout)` waits for
  the adapter to re-enumerate after an accepted System Reset. It reopens the
  prior path when present, follows a changed path only when exactly one
  candidate is present, and returns a session only when Identity matches apart
  from a new session ID and status is Ready. It never writes or resets. Pass
  the session and outcome to `EnableBusIoAfterSystemReset`. Removal of the old
  interface is observed through hidraw hangup.

Feature reads and opening a session do not send channel Output or reset the
adapter. Enabling unverified I/O also sends no Output or reset, but subsequent
channel operations can have physical effects. A matching
session ID, a path or a successful discovery does not prove that earlier
traffic is absent or authenticate the device. The user must prevent other
software, including WebHID clients, from accessing the interface while it is
in use. Discovery on an opened interface restarts inconsistent snapshots
within one 10-second budget and rejects late results. External-select
coordination, cross-process handover, fragmented requests over the bundled
backend and automatic recovery are not implemented.

From this directory, list paths as JSON strings or inspect one adapter:

```sh
dotnet run --project OpenHidBus.Cli -- device list
dotnet run --project OpenHidBus.Cli -- device info
dotnet run --project OpenHidBus.Cli -- device info --device 'PATH'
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

Validate the HID report backend, suspend observation and System Reset
recovery on hardware. Add external-select coordination and backends for other
platforms. Provide asynchronous operations with cancellation where supported.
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
