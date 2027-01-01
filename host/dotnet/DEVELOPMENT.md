# OpenHIDBus .NET host development

This guide covers building, testing and changing the .NET host. The
[README](README.md) is the user guide; the
[implementation status](implementation-status.md) records current scope and
gaps. The [shared host architecture](../../docs/design/host-architecture.md)
is a target, not a claim that every behavior is implemented or verified.

## Get started

Install the .NET 10 SDK. From `host/dotnet`:

```sh
dotnet build OpenHidBus.slnx
dotnet test OpenHidBus.slnx --no-build
dotnet run --project OpenHidBus.Cli -- --help
```

For a Release build or a Linux x64 publish:

```sh
dotnet test OpenHidBus.slnx -c Release
dotnet publish OpenHidBus.Cli/OpenHidBus.Cli.csproj -c Release -r linux-x64 --self-contained false
```

CI builds and tests the solution on Linux, Windows and macOS with .NET 10;
this is not evidence of physical HID behavior on those platforms.
See the [workflow](../../.github/workflows/host-validation.yml) and
[CI guide](../../docs/tests/github-actions.md).

Before changing behavior, read the
[protocol](../../docs/reference/openhidbus-protocol.md),
[host reference](../../docs/reference/openhidbus-host.md),
[shared host architecture](../../docs/design/host-architecture.md),
[API profiles](../api-profiles.md) and [CLI profile](../cli-profile.md).
The profiles distinguish targets from implemented compatibility. The
[Python development guide](../python/DEVELOPMENT.md) is a useful comparison,
not a substitute for the governing contract.

## Code layout

```text
OpenHidBus.Core/
  Adapter/        adapter information reads, observation state and snapshots
  Protocol/       shared identity, framing and message codecs
  Session/        host session, tracking, ownership and lifetime
  I2c/            I²C INFO and transfer codecs, channel and System.Device adapter
  Spi/            SPI INFO and exchange codecs, channel and System.Device adapter
  Backends/       backend contracts, discovery and platform HID integration
OpenHidBus.Cli/
  Commands/       device, I²C and SPI commands
  Configuration/  board configuration
OpenHidBus.Core.Tests/
  Adapter/        adapter information and validation tests
  Protocol/       current codec and vector tests
  Session/        fake-backed session, ownership and tracking tests
  I2c/ and Spi/   native channel and System.Device adapter tests
  Backends/       discovery, backend and reset-rediscovery tests
OpenHidBus.Cli.Tests/
  Commands/       device, I²C and SPI command tests
  Configuration/  board configuration tests
```

The directories group responsibilities as in the Python host: bus-specific
codecs and adapters live with their bus, while framing and identity are shared.
The session delegates adapter-information reads to its `Adapter/` component.
Unlike Python's cached information facade, the .NET public read methods
still obtain fresh snapshots. The shared `Protocol/` folder replaces Python's
`codecs.py` with multiple C# files.
Bus codec types retain the `OpenHidBus.Protocol` namespace. Cross-bus codec
tests remain under `Protocol/`; CLI entry-point and help tests remain at their
project roots.

The core project depends on HidSharp and `System.Device.Gpio` for its
compatibility API. Standard discovery and the CLI use HidSharp directly,
without backend selection. Their logical flow follows the shared architecture:

```text
CLI / application -> HostSession -> I2cChannel / SpiChannel
                         |                 |
                         +-> tracking <----+
                         +-> backend -> HidSharp / hidraw
                  protocol codecs support the layers
```

`HostSession.Open(IFeatureReportReader)` takes ownership of a supplied reader,
including on failure. `HidDiscovery.Open` opens a Feature-only session;
`HidSession.Open` uses the Linux report backend for optional channel I/O.
An application may supply an `IHostBackend` instead. Backend declarations are
low-level integration contracts, not a CLI backend option or proof that an
implementation satisfies them; see
[`IHostBackend`](OpenHidBus.Core/Backends/IHostBackend.cs).

## Session, I/O and recovery

- Discovery validates Identity and report declarations, reads INFO and reset
  status, and restarts inconsistent snapshots within one 10-second budget.
  Selection, candidate path access and opening share this deadline through
  `OpenSelected`; `CandidatePaths` bounds listing. The same retained-work
  mechanism is used for reset rediscovery. Each operation class has bounded
  worker capacity. Timeouts report independently of native calls and expose
  late cleanup through a completion task. Direct access to properties on
  HidSharp objects returned by `Candidates` is not bounded by the library.
  Invalid channel INFO is reported separately. A session change, observed
  reboot or unexpected clock-not-set state after a ready clock invalidates
  affected use; no old handle becomes safe merely because status later
  returns to Ready.
- Channel I/O requires an explicit `EnableUnverifiedBusIo()` or
  `EnableBusIoAfterSystemReset(outcome)`. The former accepts the risk of stale
  traffic and does not permit channel reset. The latter requires an accepted
  reset, observed removal, a later open, matching Identity apart from a new
  session ID, Ready status and initial clock-not-set state for every valid
  channel. Evidence can be used once; identity is not authenticated.
- `RequestSystemReset` requires `SystemResetAuthorization` asserting both that
  no earlier reset write can arrive and that board-wide reset is safe,
  including unopened SPI channels and external-select owners. It refuses
  while a channel request is active or reboot is already observed, fences
  channel Output, writes once and closes the old session whether acceptance is
  confirmed or unknown. Registered SPI owners assess safety before reset and
  retain post-reset cleanup and late writes in `LifecycleCompletion`. The outcome records acceptance, removal and any
  removal-observation error. Never automatically repeat an uncertain write.
  A zero removal wait skips observation and defers backend cleanup; the
  outcome exposes its cleanup task and time elapsed since the write settled.
- The CLI uses that zero-wait path and a shared five-second default budget
  for old-backend cleanup and read-only rediscovery. It relies on the operator
  for exclusive access and reset safety across invocations; it does not
  persist a CLI quarantine. It reports uncertainty without retrying.
- `HidSession.OpenAfterSystemReset` prefers the prior path and follows a
  changed path only for a sole candidate; it checks Identity and Ready status.
  It does not write or reset. A reserved worker enforces the outer deadline
  independently of discovery and opening. Late work retains its reservation
  until Feature and backend cleanup finish, and its completion task exposes
  errors. A process admits at most four such workers. A caller must still pass
  the outcome to `EnableBusIoAfterSystemReset` and meet its separate evidence
  requirements.
- I²C uses the current validated clock unless a rate is requested or the
  channel is initially clock-not-set. SPI with null configuration or ceiling
  uses validated current settings; an explicit ceiling is reused only while a
  confirmed command for it still describes the current clock. SPI rejects
  settings inconsistent with the board mask. Native external selection
  requires a registered board owner and independent safety evidence; the
  `System.Device.Spi` adapter remains automatic-select only.
  `ChannelPreparationException` preserves known committed settings and the
  subsequent failure.
- Channel async calls accept a cancellation token while waiting for handle or
  shared-channel admission. Once admitted, cancellation does not interrupt
  preparation or I/O; the call continues to its tracked result. This avoids
  presenting a cancelled wait as proof that submitted work was undone.
- An application can enable `IUsbMetadataInspector` before channel I/O.
  Inspection runs on the management worker at enablement, before channel
  I/O, and before Output preparation and each frame handoff. It rejects
  invalid or ambiguous evidence; unavailable evidence requires explicit
  acceptance. The policy remains enabled after failure and
  `LastUsbMetadata` is cleared before each inspection. The inspector must
  not re-enter the session or perform USB transfers and must bind its evidence
  to the actual open interface through handoff, or the backend must fence a
  relevant device change. There is no bundled platform inspector or proven
  binding between an external inspector and the bundled backend's handles.
- `CooperativeOwnership` is an optional persistent file guard, not a system-wide
  broker. Acquisition fences the file and flushes it before use; only an
  explicitly assured release marks it clean. A guard attaches to one session
  at a time and remains attached through deferred reader disposal.
  `AuthorizeHandover` retains the fence and lock for a subsequent session only
  with independently established safety assurances. It transfers neither
  channel history nor returning-device identity, and a failed open consumes
  the authorization. Disposal leaves the persistent fence in place. The caller
  must supply a stable, trusted local file. The guard-aware reset rediscovery
  overload reserves the guard across read-only attempts and requires all
  handover assurances before starting; it does not establish those assurances.
  `BeginResetRecovery` instead reserves the fence for read-only rediscovery
  before those assurances exist. `QuarantinedOwnership` can reacquire a fenced
  file for read-only inspection after process loss; neither path exposes a
  session for writes until explicit recovery and board-continuity assurances.
  Linux lock testing uses the system `flock` command.
- The tracked dispatcher allows one request at a time. Attributable Input
  faults quarantine the affected channel when its Output is settled; shared
  faults or uncertain Output can quarantine the session. A backend without
  Input ordering relative to Output submission refuses multi-frame requests
  before Output. Preserve reliable partial progress and unknown completion.

Feature calls and report validation use one reserved session worker: the
per-call limit is 3 seconds and the session discovery budget is 10 seconds.
A late call retains its worker and handle, later calls are rejected rather
than queued, and backend disposal is deferred until that call returns.
`ManagementCallTimeoutException` exposes separate call and cleanup tasks;
callers must observe late failures and close an existing session to initiate
its cleanup. Candidate enumeration has separate bounded worker capacity.
Channel waits include unmeasured allowances of
10 ms per request and response frame, 100 ms scheduling and 30 seconds. On
Linux, `CLOCK_BOOTTIME` and `CLOCK_MONOTONIC` differences observe resume.
Windows compares precise interrupt time with precise unbiased interrupt time;
macOS compares continuous and awake-only Mach time. All three bracket the
awake-clock reading with boot-clock readings to account for sampling delay.
Windows and macOS also use an unmeasured 1 ms tolerance; shorter sleeps can
accumulate. Detection depends on clock resolution and sampling and cannot
guarantee observation of every sleep or USB selective suspend. Output not yet
handed off waits for fresh Identity, INFO and status after an observed resume.
Other platforms use a stopwatch without suspend observation. The Windows and
macOS paths have not been exercised on those platforms. These allowances are
not measured latency guarantees.

## HID backend

The Linux x64/arm64 implementation uses HidSharp and a counted hidraw Feature
reader. HidSharp's `GetFeature` does not expose a returned byte count; the
reader checks the count and report ID and revalidates the opened descriptor
against the discovered candidate. It checks declared 64-byte Input, Output
and Feature reports, but cannot check USB interface or endpoint properties.
It does not use usbfs, read sysfs directly, detach drivers, clear halts or
issue USB resets.

For Feature-only discovery on macOS, an IOKit reader opens the selected
registry service, compares its report descriptor with the discovered
candidate and uses `IOHIDDeviceGetReport`'s returned byte count. Native calls
remain subject to the discovery worker's deadline and retained cleanup. This
path has fake-backed tests but no macOS hardware evidence; the bundled channel
backend remains Linux-only. Windows counted Feature access is not implemented.
Apple documents the returned count for
[`IOHIDDeviceGetReport`](https://developer.apple.com/documentation/iokit/1588659-iohiddevicegetreport);
Windows [`HidD_GetFeature`](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/hidsdi/nf-hidsdi-hidd_getfeature)
reports success or failure but not a returned byte count.

The channel backend uses interrupt Output writes and Input reads and Feature
access for management and explicit System Reset. One reader delivers Input in
arrival order and at most one Output write is unresolved. Input is not ordered
with actual Output initiation, so the backend advertises the capability as
unavailable and the session rejects all channel Output before request
registration. Invalid Input length, read error or disconnect fails the
interface. Kernel hidraw buffer overrun can lose Input without notice; a later
mismatch or timeout is not a successful result. External ownership is
required.

## Rules for changes

- Do not replay potentially executed work or reset implicitly. Cancellation
  cannot roll back a submitted operation.
- Preserve I²C transaction and SPI select boundaries; validate advertised
  capabilities and limits before Output. Derive report IDs from validated
  Identity and preserve status and reliable partial progress.
- Apply the [shared operating policy](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance):
  use validated current settings unless changed, report actual failures and
  give safety-qualified recovery guidance.
- Keep protocol, host, backend and CLI responsibilities separate. Do not log
  bus payloads or target addresses by default.
- For user-visible changes update the README and status snapshot. Add focused
  tests and distinguish implementation from verification evidence.

## Testing and evidence

Run the smallest relevant tests during development, followed by the solution
checks above when appropriate. For example:

```sh
dotnet test OpenHidBus.Core.Tests/OpenHidBus.Core.Tests.csproj
dotnet test OpenHidBus.Cli.Tests/OpenHidBus.Cli.Tests.csproj
```

Current codec tests consume shared Identity, INFO and transfer fixtures from
the [Python vectors](../python/tests/vectors/); host and backend tests use
fakes. These do not prove device, OS backend or hardware conformance. The
separate [historical corpus](../../tests/conformance/README.md) is not run by
the .NET solution and does not test the current contract. Use the
[current conformance plan](../../docs/reference/openhidbus-conformance.md)
for applicable scenarios and record platform, backend, board, firmware,
fixture and omitted evidence for hardware results.

Do not run bus probes, resets or other physical operations without explicit
authorization and appropriate board and peripheral safety checks. The current
[verification gaps](implementation-status.md#verification-gaps) are not
closed by a successful build or fake-backed test run.
