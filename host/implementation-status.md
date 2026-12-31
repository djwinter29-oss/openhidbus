# Host implementation status

This snapshot is separate from the [host architecture target](../docs/design/host-architecture.md).

## CLI status

Python provides read-only discovery and information; its bounded I²C/SPI CLI
frontends are present but fail closed because the bundled backend cannot prove
channel-Output safety. .NET provides read-only information
and experimental I²C/SPI command frontends on Linux; its bundled backend
currently rejects all channel Output. Rust
currently provides a read-only subset. The
[shared CLI profile](cli-profile.md) is a target, not a claim of
complete implementation or drop-in i2c-tools or spidev_test compatibility.
It preserves library-owned transaction, safety and recovery boundaries.
Python does not coordinate other processes or issue an OS-level USB reset;
the bundled backend currently refuses channel Output. The Python CLI and
`SpiDev` compatibility facade require a verified board-wide polarity mask and
a no-external-selects declaration; native SPI handles also support a
caller-supplied external-select coordinator.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](python/README.md) and its [development guide](python/DEVELOPMENT.md) provide read-only HID discovery plus API/CLI frontends. The bundled backend refuses channel Output before a request is registered because it cannot prove Input/Output initiation ordering or a clean traffic boundary for the active session. Callers must separately ensure exclusive ownership; `bus_io=True` does not provide it. Sequence state is transient to the active channel context and is not transferred between owners. Native I²C supports explicit seven-bit and capability-gated ten-bit addresses; the facade and CLI remain seven-bit. Explicit channel/System Reset APIs and a caller-supplied external-select coordinator exist but cannot perform channel Output through the bundled backend. It is not a drop-in replacement. See the [Python status](python/implementation-status.md) for gaps. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](dotnet/README.md) has current-protocol codecs, Linux device information, experimental I²C/SPI CLI frontends and tracked native channel APIs. Bounded `System.Device.I2c` and `System.Device.Spi` subsets are available, but all channel Output is currently rejected because the bundled backend cannot prove Input/Output initiation ordering. The public `EnableUnverifiedBusIo` mode still permits unknown sequence history with a custom backend that claims ordering, without a separate clean-traffic-boundary capability; this diverges from the current host target. A session-wide admission gate also serializes distinct channels. Caller-directed native Channel Reset and System Reset APIs and verified-restart checks are available; CLI reset is disabled. External-select coordination exists on native SPI handles; cross-process handover and automatic recovery are not implemented. See the [.NET status snapshot](dotnet/implementation-status.md) for details and limited read-only hardware observation. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](rust/README.md) has unpublished current-protocol codecs, Linux HIDAPI discovery/Feature access, a read-only CLI subset and experimental tracked I²C and automatic-select SPI APIs. It still permits channel Output from `TrackedSession::unverified` using caller-supplied sequence history; its fresh-session path also accepts caller evidence without backend proof of a clean old-traffic boundary. Those paths do not meet the current target, where caller assertions cannot replace backend queue-isolation evidence. Its in-process handover token also transfers sequence state, which is outside the target; sequence state is volatile and must not be transferred to another owner. The HIDAPI backend permits single-frame Output only and does not establish actual Output/Input initiation ordering or old-traffic exclusion. Channel reset requires caller-evidenced fresh or in-process handed-over history; an explicitly authorized System Reset write is also available. External-select coordination, cross-process handover and automatic recovery are not implemented. |

## Backend status

The host libraries do not provide a system-wide ownership broker. .NET has an
optional persistent file guard for participating clients using the same
trusted file; it does not exclude other software or establish old-traffic or
board identity evidence. Rust's experimental in-process handover token
transfers sequence state, which is outside the target, and does not coordinate
ownership or prove that old traffic is absent; its separate unverified-session
API still permits channel Output without a clean boundary.

### Channel admission and transport capability

| Backend | Cross-channel admission | Fragmented Output | END attribution and old-traffic boundary |
| --- | --- | --- | --- |
| Python HIDAPI | Fake-backed tests exercise concurrent independent channels; hardware concurrency is unverified. | Rejected before preparation. | The bundled backend declares Input/Output ordering and a clean traffic/sequence boundary unavailable; channel I/O is rejected before request registration. |
| .NET HidSharp / Linux hidraw | A session-wide admission gate serializes channel operations; independent-channel progress in the target is not implemented. | Rejected before submission. | The bundled backend cannot prove Input/Output initiation ordering, so the session rejects all channel Output before reserving a request. The public unverified-history mode plus ordering-only backend capability does not establish a clean old-traffic boundary for custom backends. Native delivery and queue exclusion remain unproven. |
| Rust HIDAPI / Linux | The current API serializes all channels. | The bundled backend rejects it; a caller-supplied backend may claim ordered delivery, but the library cannot prove that claim. | No backend capability establishes a clean old-traffic boundary for initial channel use. `start_output` reports `Started` after queuing work to its writer thread, not after evidence that the HID write has begun; the response-attribution contract therefore lacks demonstrated actual Output/Input initiation ordering. `check_handover` only checks currently pending state and cannot exclude late host-buffered traffic. HIDAPI cannot report Input dropped before the reader observes it; native queue exclusion and hardware behavior are unverified. |

These are current documentation and investigation targets, not conformance pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery, INFO decoding and conservative report-declaration checks have fake-backed tests. The backend is HIDAPI-only (no sysfs reads or USB reset) and prefers the `hidapi` package's hidraw backend on Linux. Available bus type and interface metadata is inspected, but USB interface class and endpoint properties are not checked. On 2026-12-29, process-isolated HIDAPI 0.15.0 and 0.16.0 discovery cases passed on Linux 7.0.0-42, Python 3.14.4 and an identified Pico 2/RP2350 adapter without Output. Requests spanning several Output reports are rejected before preparation. | HIDAPI 0.15 or later is accepted with no version gate; C handles live in child processes. A separate diagnostic handle is used when a second open of the path succeeds; otherwise diagnostics fail fast while the owner is busy. On 2026-12-29, `i2cdetect -y 0` completed with the 0.15 libusb backend, and, after a firmware System Reset re-enumerated the adapter, three consecutive scans completed with the 0.15 hidraw backend on the RP2350 adapter. One earlier hidraw-backend scan ended with completion unknown and an inhibited channel; its cause was not established. Later the same day, `ohbp device reset` was accepted and the adapter re-enumerated, but the CLI correctly refused to confirm the restart: the flashed image reported session ID 2 before and after every boot, matching the earlier firmware scheme rather than the current source, which issues a new session ID on each boot. A subsequent scan on that image ended with completion unknown after an invalid response. These results need repeating after flashing the current firmware. External ownership remains required. | Interrupt Output/Input ordering, bus transactions with responding targets, suspend and reconnect still need current Linux/Pico evidence. |
| Python HIDAPI on Windows or macOS | Discovery and Feature information use a process-isolated handle. Channel I/O is rejected because the backend cannot establish the required ordering and clean-boundary guarantees; endpoint and interface properties are not checked. | Exclusivity and native queue behavior remain unverified | Unverified |
| .NET HidSharp / Linux hidraw | Candidate listing, report declaration checks and counted Linux x64/arm64 Feature reads implemented. The channel backend is HID-only (no usbfs, sysfs reads or USB reset); USB interface and endpoint properties are not checked by the bundled backend. An optional caller-supplied metadata policy exists, but no platform inspector or proven binding to the bundled backend is supplied. The session rejects all channel Output until initiation ordering is established. | Feature calls have independent deadlines; one ordered Input reader and one output write at a time. External ownership remains required; hardware behavior unverified | Fail-closed capability and ordering logic have fake-backed tests; native Output/Input ordering, suspend and reconnect on hardware unverified |
| Rust HIDAPI / Linux | Discovery, report declaration checks and counted Feature reads implemented. The backend is HIDAPI-only (no direct USB access, sysfs reads or USB reset); USB interface and endpoint properties are not checked. The experimental channel backend permits single-frame Output only. | Separate Feature, Input and Output handles; one ordered Input reader and one outstanding Output write. External ownership remains required; hardware behavior unverified | Handoff, ordering and failure logic has fake-backed tests; actual Output/Input initiation ordering, old-queue exclusion, suspend and reconnect on hardware unverified |
