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
| Application and CLI | Read-only discovery and adapter information, operator-confirmed reset, and experimental bounded I²C and SPI commands are available on Linux. Feature-only macOS discovery is implemented but not platform-validated. Bus commands support board configuration. See the [README](README.md) for selection, output and safety details. |
| Language API | Disposable sessions, experimental native I²C and SPI handles, and bounded `System.Device.I2c` and `System.Device.Spi` adapters exist. |
| Adapter information | The session delegates fresh Identity, INFO and reset-status reads to its adapter-information component, validates report declarations, and reports unavailable channel INFO. Optional caller-supplied USB metadata inspection validates observed properties and requires explicit acceptance when unavailable. |
| Channels and session | I²C transfers, counted reads and probes, native automatic- and external-select SPI exchanges, controls, request tracking, deadlines and quarantine exist. External selection requires a caller-supplied board owner and safety evidence. Bus I/O requires explicit history selection. Verified restart requires the documented reset and removal evidence. Native channel cancellation is supported while waiting for admission, not after work is admitted; it does not roll back device work. The host does not automatically retry bus operations, reset channels or perform recovery. |
| Codecs | Current Identity, INFO, control, frame and transfer codecs are implemented in `OpenHidBus.Protocol`. |
| Backend | HidSharp discovery, a Linux x64/arm64 hidraw Feature reader and a macOS Feature-only IOKit reader are implemented; the macOS reader is unverified on that platform. The experimental Linux channel backend uses HID Feature, interrupt Output and Input; it admits only single-frame Output requests. Caller-supplied backends must meet their declared contracts. |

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
| Fragmented Output | The bundled backend rejects requests requiring multiple Output frames before sending them. Its Input/Output ordering gap also affects single-frame response attribution; see below. |
| Platform integration | Windows needs a Feature reader that validates the received length and report ID and binds descriptor validation to its open handle. The Windows HID Feature IOCTL can report a byte count, but its documented output leaves the report-ID byte unchanged; checking the requested ID in that buffer would not verify the received ID. Channel access beyond Linux x64/arm64 also needs a backend with the required handle binding, ordering and recovery guarantees. No bundled USB metadata inspector establishes the required binding to backend handles. Suspend observation uses bracketed clock samples on Linux, Windows and macOS; Windows and macOS use a 1 ms tolerance. None guarantees detection of every sleep or USB selective suspend; other platforms have no bundled observer. |

### Output ordering

The session can encode fragmented messages and wait for each frame, but the
bundled backend schedules Output on a separate worker while another thread
reads Input. A matching response can be observed before the Output write
actually begins or completes. The backend currently reports successful
delivery after the write returns without establishing whether that response
could have followed this Output. A stale response can therefore be committed
for a single-frame request.

Supporting fragmented Output requires ordering Input observation with actual
Output initiation and establishing exactly-once, in-order delivery before
sending each later frame. Merely enabling the existing fragmented-output flag
would not provide those guarantees. A caller-supplied backend can support
fragmented requests if it establishes them.

### Ownership and recovery

Ordinary bus access does not require transferring history from an earlier
owner. Open a session and explicitly enable unverified bus I/O; the caller
must prevent competing access and accept that earlier traffic could make a
response stale. The session still tracks its own operations and enforces
pending checks and recovery restrictions. See the [README](README.md#opening-a-bus-session).

A stronger, trusted handover within the same device session is optional and
not implemented: it would transfer verified channel history, pending checks
and restrictions to the next owner. The optional cooperative guard coordinates
only clients using the same guard; it does not transfer this state, exclude
other software or prove physical board identity. Guarded reset rediscovery and
fenced-file reacquisition provide read-only inspection until the caller
establishes the required recovery and board-continuity assurances. A verified
restart is a separate path and requires the documented reset and removal
evidence.

### Comparison with Python

The Python implementation is useful prior art, not evidence that these entire
requirements are met.

| Area | Python implementation and limit |
| --- | --- |
| External SPI selects | Python provides a [coordinator interface](../python/src/openhidbus/spi/channel.py) and invokes preparation, cleanup and lifecycle callbacks in its [SPI channel](../python/src/openhidbus/spi/host_channel.py). Those calls are synchronous, and the code does not establish the full required cross-session physical-safety and bounded-callback guarantees. |
| Fragmented Output | Python [sends fragments and coordinates END with Input](../python/src/openhidbus/session/channels.py), but records END handoff before invoking the native worker. That is not evidence that the bundled .NET backend orders Input with actual submission initiation or supplies its required delivery evidence. Copying the flag alone would not satisfy the backend contract. |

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
