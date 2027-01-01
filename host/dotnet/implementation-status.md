# .NET host implementation status

This is a snapshot of the .NET implementation and its limitations, not a claim
of full conformance to the [host architecture](../../docs/design/host-architecture.md),
[protocol](../../docs/reference/openhidbus-protocol.md) or
[shared CLI profile](../cli-profile.md). The [README](README.md) describes
user-facing behavior; the [development guide](DEVELOPMENT.md) explains the
implementation and checks.

## Architecture mapping

| Responsibility | Current implementation |
| --- | --- |
| Application and CLI | Read-only discovery and adapter information, operator-confirmed reset, and experimental I²C and SPI command frontends are available on Linux. The bundled backend rejects all channel Output until Input/Output initiation ordering is established, so bus commands do not currently perform transfers. Feature-only macOS discovery is implemented but not platform-validated. See the [README](README.md) for selection, output and safety details. |
| Language API | Disposable sessions, experimental native I²C and SPI handles, and bounded `System.Device.I2c` and `System.Device.Spi` adapters exist. |
| Adapter information | The session delegates fresh Identity, INFO and reset-status reads to its adapter-information component, validates report declarations, and reports unavailable channel INFO. Optional caller-supplied USB metadata inspection validates observed properties and requires explicit acceptance when unavailable. |
| Channels and session | I²C transfers, counted reads and probes, native automatic- and external-select SPI exchanges, controls, request tracking, deadlines and quarantine exist. External selection requires a caller-supplied board owner and safety evidence. `EnableUnverifiedBusIo` still permits unknown prior history; this diverges from the current clean-boundary target. The bundled backend independently blocks all Output, but a custom backend with ordering enabled can submit with that unknown history. The session-wide admission gate serializes different channels. Verified restart requires the documented reset and removal evidence. Native channel cancellation is supported while waiting for admission, not after work is admitted; it does not roll back device work. The host does not automatically retry bus operations, reset channels or perform recovery. |
| Codecs | Current Identity, INFO, control, frame and transfer codecs are implemented in `OpenHidBus.Protocol`. |
| Backend | HidSharp discovery, a Linux x64/arm64 hidraw Feature reader and a macOS Feature-only IOKit reader are implemented; the macOS reader is unverified on that platform. The Linux HID report backend does not establish Input/Output initiation ordering and now refuses all channel Output. Caller-supplied backends must explicitly provide that guarantee before channel Output is admitted. |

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
| Output initiation ordering | The bundled backend cannot order Input observation against actual Output initiation. The session therefore rejects all channel Output before request registration; callers cannot override this gate. A backend must prove this ordering before it may opt in. The backend contract has no separate clean-traffic-boundary/sequence-history capability. |
| Unknown history and clean boundary | `EnableUnverifiedBusIo` can enable requests with a randomized sequence baseline but no proof that previous adapter work or host-buffered Input/Output is excluded. A custom backend that claims initiation ordering can therefore submit such requests. Align with the current target by removing this opt-in and requiring verified history or a new session plus a backend-established old-traffic boundary. |
| Fragmented Output | The bundled backend does not support fragmented Output. A backend may opt in only after proving ordered, exactly-once delivery for every fragment. |
| Cross-channel concurrency | `TrackedChannelSession` holds one session-wide admission semaphore for an exchange, so different channels cannot progress concurrently. The host architecture calls for per-channel serialization and independent-channel progress where hardware permits. |
| Platform integration | Windows needs a Feature reader that validates the received length and report ID and binds descriptor validation to its open handle. The Windows HID Feature IOCTL can report a byte count, but its documented output leaves the report-ID byte unchanged; checking the requested ID in that buffer would not verify the received ID. Channel access beyond Linux x64/arm64 also needs a backend with the required handle binding, ordering and recovery guarantees. No bundled USB metadata inspector establishes the required binding to backend handles. Suspend observation uses bracketed clock samples on Linux, Windows and macOS; Windows and macOS use a 1 ms tolerance. None guarantees detection of every sleep or USB selective suspend; other platforms have no bundled observer. |

### Output ordering

The bundled backend schedules Output on a separate worker while another thread
reads Input. A matching response can be observed before the Output write
actually begins. It cannot prove the required ordering, so the backend advertises
that limitation and the tracked session rejects every channel request before
Output. `EnableUnverifiedBusIo` does not bypass this backend capability gate.

Supporting single-frame Output requires the backend to establish Input
observation order relative to actual Output initiation and provide terminal
delivery evidence. Fragmented Output additionally requires exactly-once,
in-order delivery before each later frame. Merely enabling a capability flag
does not establish these guarantees.

### Ownership and recovery

The caller must prevent competing access and establish the required clean
traffic boundary. Explicitly enabling unverified history does not prove that
old Input or Output is excluded and does not override the backend's ordering
capability gate. See the [README](README.md#opening-a-bus-session).

The host target does not transfer sequence history, pending checks or
restrictions to another owner. The optional cooperative guard coordinates only
clients using the same guard; it does not transfer channel state, exclude
other software or prove physical board identity. The public
`EnableUnverifiedBusIo` option remains an implementation divergence: it can
permit unknown sequence history with an ordering-capable custom backend, but
does not establish the required clean traffic boundary. Guarded reset
rediscovery and fenced-file reacquisition provide read-only inspection until
the caller establishes the required recovery and board-continuity assurances.
A verified restart is a separate path and requires the documented reset and
removal evidence.

### Comparison with Python

The Python implementation is useful prior art, not evidence that these entire
requirements are met.

| Area | Python implementation and limit |
| --- | --- |
| External SPI selects | Python provides a [coordinator interface](../python/src/openhidbus/ohbp/spi_channel.py) and invokes preparation, cleanup and lifecycle callbacks in its [SPI channel](../python/src/openhidbus/ohbp/spi_host_channel.py). Preparation and lifecycle notification are synchronous; `finish_exchange` is retained asynchronous cleanup and may overlap lifecycle callbacks. The coordinator receives the requested mode and correlated-response attribution, but the library cannot establish physical pin state, cross-session continuity or bounded callback completion. |
| Fragmented Output | Python [sends fragments and coordinates END with Input](../python/src/openhidbus/ohbp/channels.py), but records END handoff before invoking the native worker. That is not evidence that the bundled .NET backend orders Input with actual submission initiation or supplies its required delivery evidence. Copying the flag alone would not satisfy the backend contract. |

## Verification gaps

- Bounded discovery, reset recovery and adapter-information latency have not
  been validated on hardware. Raw HidSharp objects from `Candidates` expose
  platform properties outside the library's deadline; use `CandidatePaths`
  or `OpenSelected` for bounded path access.
- Current-contract conformance verification is incomplete. The historical
  corpus does not establish current-contract conformance.
- USB metadata inspection has no validated OS inspector or real-device binding.
- Cooperative guard crash and power-loss persistence, physical-device binding,
  hardware reset handover and other OS/filesystem combinations remain unverified.
- Fragmented Output requires independently established backend ordering and
  delivery guarantees; a caller-supplied declaration alone is not evidence.
- The bundled channel backend and CLI scanning have not been hardware-validated. I²C/SPI
  traffic, Output/Input ordering, loss, timeout, suspend, disconnect,
  reconnect and System Reset recovery need evidence on named OS/backend,
  firmware, board and peripheral combinations. Electrical behavior and
  physical safety need appropriate instrumentation.
- External-select preparation, retained cleanup and reset coordination have
  not been validated electrically or on hardware.
- The CLI reset path has not been validated on hardware. Its exclusive-access
  and board-safety assurances are supplied by the operator and are not
  coordinated across CLI invocations.
  Uncertain acceptance or a return timeout is reported before waiting for
  pending recovery or cleanup, which may remain blocked indefinitely.
- HID behavior on Windows, macOS and Linux arm64 hardware remains unverified.
  USB interface and endpoint checks, queue-loss detection and backend lifetime
  guarantees need separate platform-specific verification where applicable.
- Windows and macOS suspend observation has not been exercised on either platform.
- `System.Device` mappings need broader upstream API comparison and physical
  transaction, select and failure evidence. The shared CLI still needs
  profile syntax, output, error, exit, frontend behavior and safety verification.

An unverified entry is not itself a claim that the feature is unsupported.
