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
| Application and CLI | `device list` and `device info` provide read-only discovery and Linux information. Experimental `i2cdetect`, `i2cget`, `i2cset`, `i2ctransfer` and `spidev_test` perform bounded operations with confirmation and known-result reporting. Bus commands use the version-1 board configuration; `--version` is supported. `device info` emits human-readable output instead of the earlier .NET JSON object, so scripts consuming JSON must change. `device reset` refuses without opening an adapter because durable reset quarantine is not available. Explicit paths limit descriptor inspection to that path; unfiltered discovery fails if a descriptor cannot be inspected. |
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

## Implementation gaps

These are differences from the architecture or the proposed
[CLI](../cli-profile.md) and [API](../api-profiles.md) profiles, not a
statement that every optional feature is required for every application.

| Area | Remaining work or limitation |
| --- | --- |
| CLI commands | `device reset` is unavailable until reset quarantine survives CLI invocations. The implemented I²C and SPI forms are bounded subsets; other proposed profile forms still need implementation assessment. |
| `System.Device` I²C and SPI | The synchronous I²C adapter supports non-reserved seven-bit addresses and preserves combined transactions. The SPI adapter supports automatic-select, four-wire, eight-bit, zero-delay transactions with a caller-supplied safety assertion and per-exchange clock ceiling. The caller must reuse the safety object to carry its in-process quarantine; after recovery it accepts only the returning session verified with that reset outcome. It does not coordinate other processes or independently establish board safety. |
| External SPI selects | Native SPI currently requires automatic selection and an explicit no-external-selects declaration. There is no coordinator for externally driven selects, including their preparation, cleanup and reset safety boundaries. |
| Fragmented Output | The bundled Linux channel backend rejects multi-frame Output before submission because it does not establish Input ordering relative to Output initiation. Fragment support in the host tracker requires a caller-supplied backend that meets the ordering and delivery contract. |
| Platform integration | Counted Feature reads and the bundled channel backend are limited to Linux x64/arm64. Non-Linux suspend observation is not implemented. No platform USB metadata inspector is supplied; the bundled backend cannot establish the required binding between separately inspected OS properties and its handles. |
| Ownership and recovery | An optional persistent file guard coordinates participating clients that use the same trusted lock file. It fences before use and requires explicit safety assurances to clear a fence; it is not a system-wide broker and cannot identify the physical resource or exclude nonparticipants. One guard attaches to one session; cross-session reset handover is not implemented. Callers must still prevent competing access. |

## Verification gaps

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
- The cooperative guard has fake-session and local Linux process-lock tests.
  Crash and power-loss persistence, physical-device binding, reset handover
  and other OS/filesystem combinations remain unverified.
- Fragmented Output requires independently established backend ordering and
  delivery guarantees; a caller-supplied declaration alone is not evidence.
- The bundled channel backend and CLI scanning have not been hardware-validated. I²C/SPI
  traffic, Output/Input ordering, loss, timeout, suspend, disconnect,
  reconnect and System Reset recovery need evidence on named OS/backend,
  firmware, board and peripheral combinations. Electrical behavior and
  physical safety need appropriate instrumentation.
- Cross-platform builds and fake-backed tests do not establish HID behavior
  on Windows or macOS or Linux arm64 hardware. USB interface and endpoint
  checks, queue-loss detection and backend lifetime guarantees need separate
  platform-specific evidence where applicable.
- `System.Device` mappings need broader upstream API comparison and physical
  transaction, select and failure evidence. The shared CLI still needs
  profile syntax, output, error, exit, frontend behavior and safety verification.

## Verification evidence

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
