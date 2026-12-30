# .NET host implementation status

This is a snapshot of the .NET implementation and its evidence, not a claim
of full conformance to the [host architecture](../../docs/design/host-architecture.md),
[protocol](../../docs/reference/openhidbus-protocol.md) or
[shared CLI profile](../cli-profile.md). The [README](README.md) describes
user-facing behavior; the [development guide](DEVELOPMENT.md) explains the
implementation and checks.

## Architecture mapping

| Responsibility | Current implementation |
| --- | --- |
| Application and CLI | `device list` and `device info` provide read-only discovery and Linux information. `device reset` sends one operator-confirmed reset and checks the returning identity and Ready status. Experimental `i2cdetect`, `i2cget`, `i2cset`, `i2ctransfer` and `spidev_test` perform bounded operations with confirmation and known-result reporting. Bus commands use the version-1 board configuration; `--version` is supported. `device info` emits human-readable output instead of the earlier .NET JSON object, so scripts consuming JSON must change. Explicit paths limit descriptor inspection to that path; unfiltered discovery fails if a descriptor cannot be inspected. |
| Language API | Disposable sessions, experimental native I²C and SPI handles, and bounded `System.Device.I2c` and `System.Device.Spi` adapters exist. |
| Adapter information | The session delegates fresh Identity, INFO and reset-status reads to its adapter-information component, validates report declarations, and reports unavailable channel INFO. Optional caller-supplied USB metadata inspection validates observed properties and requires explicit acceptance when unavailable. |
| Channels and session | I²C transfers, counted reads and probes, automatic-select SPI exchanges, controls, request tracking, deadlines and quarantine exist. Bus I/O requires explicit history selection. Verified restart requires the documented reset and removal evidence. Native channel cancellation is supported while waiting for admission, not after work is admitted; it does not roll back device work. The host does not automatically retry bus operations, reset channels or perform recovery. |
| Codecs | Current Identity, INFO, control, frame and transfer codecs are implemented in `OpenHidBus.Protocol`. Shared current-contract fixtures exercise codec behavior. |
| Backend | HidSharp discovery and a Linux x64/arm64 hidraw Feature reader are implemented. The experimental Linux channel backend uses HID Feature, interrupt Output and Input; it admits only single-frame Output requests. Caller-supplied backends must meet their declared contracts. |

`ReadInformation`, `ReadI2cInfo`, `ReadSpiInfo` and `ReadSystemStatus` perform
fresh Feature reads; there is no public cached adapter-information view.
Invalid individual channel INFO is reported as unavailable in a full
snapshot; transport errors are surfaced. The component retains clock
observations for session-change and SPI coordination checks, not as a
replacement for these reads. A full snapshot is collected sequentially,
not atomically, and fresh INFO alone does not establish stream synchronization
or exclude earlier traffic.

`CandidatePaths` and `OpenSelected` bound candidate property access and,
for opening, selection through validation under one deadline. Late work and
cleanup remain owned; the deadline does not cancel native calls.

## Implementation gaps

These are known missing implementation capabilities relative to the
[host architecture](../../docs/design/host-architecture.md) and proposed
[CLI profile](../cli-profile.md). Intentional API subsets are described in the
[API profiles](../api-profiles.md); verification work is listed separately.

| Area | Remaining implementation work |
| --- | --- |
| External SPI selects | Add native external-select coordination, including preparation, outcome-aware cleanup, lifecycle notifications, reset barriers and physical-uncertainty handling. Until then, native SPI requires automatic selection and a no-external-selects declaration. |
| Fragmented Output | Provide a bundled backend that establishes the required Input/Output ordering and delivery guarantees for multi-frame Output. The Linux backend currently rejects such requests before submission; a suitable caller-supplied backend can support them. |
| Platform integration | Provide counted Feature reads and channel backends beyond Linux x64/arm64, suspend observation on platforms other than Linux, Windows and macOS, and a USB metadata inspector with a binding to the actual backend handles. These facilities are not supplied by the bundled backend. The implemented suspend observer uses a 50 ms threshold and does not guarantee detection of shorter sleeps. |
| Ownership and recovery | Add trusted transfer of channel history, pending checks and restrictions for same-session handover. Guarded reset rediscovery and fenced-file reacquisition support read-only inspection before caller-established recovery and board-continuity assurances. They do not transfer history or prove physical board identity. The guard coordinates participating clients only and cannot identify physical hardware or exclude nonparticipants. |

### Comparison with Python

The Python implementation is useful prior art, not evidence that these entire
requirements are met. None of the following comparisons closes the associated
.NET gap.

| Area | Python implementation and limit |
| --- | --- |
| External SPI selects | Python provides a [coordinator interface](../python/src/openhidbus/spi/channel.py) and invokes preparation, cleanup and lifecycle callbacks in its [SPI channel](../python/src/openhidbus/spi/host_channel.py). Those calls are synchronous, and the code does not establish the full required cross-session physical-safety and bounded-callback guarantees. |
| Fragmented Output | Python [sends fragments and coordinates END with Input](../python/src/openhidbus/session/channels.py), but records END handoff before invoking the native worker. That is not evidence that the bundled .NET backend orders Input with actual submission initiation or supplies its required delivery evidence. Copying the flag alone would not satisfy the backend contract. |
| Platform integration | Python uses [HIDAPI](../python/src/openhidbus/backends/hidapi_process.py) and implements clocks for Linux, Windows and macOS in its [session](../python/src/openhidbus/session/connection.py). This does not supply a .NET backend, suspend observation for other platforms, or a USB metadata inspector bound to .NET backend handles. Python's platform support is not evidence of hardware behavior. |
| Ownership and recovery | Python's [adapter open API](../python/src/openhidbus/adapter/facade.py) exposes explicitly unverified bus I/O; no trusted transfer of channel history, pending checks and restrictions is established by that API. |

## Verification gaps

- Bounded ordinary discovery and reset recovery have fake-backed timing and
  cleanup coverage, not platform or hardware evidence. Raw HidSharp objects
  from `Candidates` expose platform properties outside the library's deadline;
  use `CandidatePaths` or `OpenSelected` for bounded path access.
- Current Identity, INFO and transfer vectors and fake-backed session, channel,
  HID and CLI tests cover selected behavior, including scan results and
  interruption; they are not a complete
  current-contract conformance suite. The historical corpus is not
  current-contract evidence. The 8 shared transfer vectors and 12 invalid
  response vectors run as individually named .NET test cases.
- Fake-backed [adapter-information tests](OpenHidBus.Core.Tests/Adapter/AdapterInformationTests.cs)
  cover fresh individual reads, unavailable INFO, read failures and session
  mismatches. They do not measure real-device read latency or verify hardware.
- The optional USB metadata policy has fake-inspector coverage, including
  invalid and ambiguous observations, unavailable evidence, bounded inspection
  and fencing after a binding change between fragments. These tests do not
  validate an OS inspector or a real device binding.
- The cooperative guard has fake-session, read-only quarantine recovery,
  assured reset-handover, blocked discovery cleanup and local Linux process-lock tests. Crash and
  power-loss persistence, physical-device binding, hardware reset handover and
  other OS/filesystem combinations remain unverified.
- Fragmented Output requires independently established backend ordering and
  delivery guarantees; a caller-supplied declaration alone is not evidence.
- The bundled channel backend and CLI scanning have not been hardware-validated. I²C/SPI
  traffic, Output/Input ordering, loss, timeout, suspend, disconnect,
  reconnect and System Reset recovery need evidence on named OS/backend,
  firmware, board and peripheral combinations. Electrical behavior and
  physical safety need appropriate instrumentation.
- The CLI reset path has fake-backed command and rediscovery coverage, not a
  hardware reset run. Its exclusive-access and board-safety assurances are
  supplied by the operator and are not coordinated across CLI invocations.
  Uncertain acceptance or a return timeout is reported before waiting for
  pending recovery or cleanup, which may remain blocked indefinitely.
- Cross-platform builds and fake-backed tests do not establish HID behavior
  on Windows or macOS or Linux arm64 hardware. USB interface and endpoint
  checks, queue-loss detection and backend lifetime guarantees need separate
  platform-specific evidence where applicable.
- Windows and macOS suspend observation has fake-clock coverage but has not
  been exercised on either platform.
- `System.Device` mappings need broader upstream API comparison and physical
  transaction, select and failure evidence. The shared CLI still needs
  profile syntax, output, error, exit, frontend behavior and safety verification.

## Verification evidence

- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 295 Core and 117 CLI tests on Linux x64, including fake-backed
  discovery deadlines, late cleanup and reset recovery. No hardware or
  cross-platform HID behavior was verified.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 289 Core and 115 CLI tests on Linux x64. These include fake-backed
  reset confirmation, uncertain writes, timeout and cleanup; no physical
  reset or cross-platform HID behavior was exercised.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 289 Core and 106 CLI tests on Linux x64 using SDK 10.0.116, including
  fake-backed blocked candidate discovery, report validation and cleanup.
  No hardware or cross-platform HID behavior was verified.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 282 Core and 104 CLI tests on Linux x64 using SDK 10.0.116, including
  fake-backed blocked rediscovery, bounded capacity and deferred cleanup.
  This did not verify physical reset recovery or native behavior on other OSes.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 271 Core and 104 CLI tests on Linux x64 using SDK 10.0.116, including
  fake-backed read-only quarantine recovery and late rediscovery rejection.
  This did not verify physical reset recovery or crash persistence.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 261 Core and 104 CLI tests on Linux x64 using SDK 10.0.116, including
  fake-backed guarded rediscovery, suspend-clock and clock-failure tests.
  Windows and macOS native clock calls and physical reset recovery were not
  exercised.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore --nologo`
  passed 252 Core and 104 CLI tests on Linux x64 using SDK 10.0.116, including
  fake-backed guard handover and reset tests. This did not verify physical
  reset recovery or crash persistence.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore`
  passed 245 Core and 104 CLI tests on Linux x64 using SDK 10.0.116 after the
  adapter-information refactor, including uncommitted changes.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --no-restore`
  passed 245 Core and 104 CLI tests on Linux x64 using SDK 10.0.116, after
  removing the historical .NET codec and its tests. The separate historical
  corpus remains available but is not current-contract evidence.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.slnx -c Release --nologo`
  passed 462 Core and 101 CLI tests on Linux x64 using SDK 10.0.116,
  including the historical .NET codec tests and uncommitted changes. These
  are software tests, not hardware verification.
- On 2026-12-30, `dotnet test host/dotnet/OpenHidBus.Cli.Tests/OpenHidBus.Cli.Tests.csproj --no-restore`
  passed 96 tests using SDK 10.0.116, including fake-backed I²C read,
  write/combined-transfer transaction shapes, parsing and saved-rate
  confirmation, reliable partial data, unknown completion and interruption.
  The run did not execute physical bus operations or establish hardware
  behavior.
- On 2026-12-30, `dotnet build host/dotnet/OpenHidBus.slnx --no-restore`
  passed on Linux x64 with SDK 10.0.116, with zero warnings and zero errors.
- On 2026-12-30, the local Linux x64 Release test run passed 424 .NET tests
  using SDK 10.0.116, including the scan tests with fake probes, a fake
  channel backend and the CLI version test. The run included uncommitted
  worktree changes; it did not exercise bus traffic on hardware.
- On 2026-12-30, read-only `device info --device /dev/hidraw5` and filtered
  listing succeeded locally on Linux x64 with one Pico 2/RP2350 adapter.
  Firmware revision and a complete USB capture were not recorded. This is
  limited discovery/Feature-read observation, not device, bus, hardware
  conformance or broad platform evidence.

The [conformance plan](../../docs/reference/openhidbus-conformance.md) and
[evidence levels](../../tests/conformance/README.md#evidence-levels)
describe what must be recorded. An unverified entry is not itself a claim that
the feature is unsupported.
