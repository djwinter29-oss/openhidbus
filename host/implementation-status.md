# Host implementation status

This snapshot is separate from the [host architecture target](../docs/design/host-architecture.md).

## CLI status

Python provides the reference frontend, with a bounded I²C/SPI CLI and read-only
information on Linux, Windows and macOS. .NET provides read-only information
and experimental bounded I²C/SPI commands on Linux; Rust
currently provides a read-only subset. The
[shared CLI profile](cli-profile.md) is a target, not a claim of
complete implementation or drop-in i2c-tools or spidev_test compatibility.
It preserves library-owned transaction, safety and recovery boundaries.
Python uses unverified history, does not coordinate other processes and
issues no OS-level USB reset; recovery uses the firmware System Reset. SPI use requires a
verified board-wide polarity mask and no-external-selects declaration.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](python/README.md) and its [development guide](python/DEVELOPMENT.md) describe a library, direct HID support and fake-backed tests. Native I²C supports explicit seven-bit and capability-gated ten-bit addresses; the facade and CLI remain seven-bit. Explicit channel and System Reset APIs and a caller-supplied external-select coordinator are implemented. It is not a drop-in replacement. See the [Python status](python/implementation-status.md) for implementation and verification gaps. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](dotnet/README.md) has current-protocol codecs, Linux device information, bounded I²C/SPI CLI commands and tracked native channel APIs. Bounded `System.Device.I2c` and `System.Device.Spi` subsets are available. Its experimental Linux HidSharp/hidraw channel backend uses HID Feature, Output and Input reports, permits single-frame Output only and has not been hardware-validated. Explicit native System Reset and verified-restart checks are available; CLI reset is disabled. External-select coordination, cross-process handover and automatic recovery are not implemented. See the [.NET status snapshot](dotnet/implementation-status.md) for gaps and limited read-only hardware observation. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](rust/README.md) has unpublished current-protocol codecs, Linux HIDAPI discovery/Feature access, a read-only CLI subset and experimental tracked I²C and automatic-select SPI APIs. Its experimental Linux channel backend uses only HIDAPI Feature, Output and Input calls, permits single-frame Output only and has not been hardware-validated. Channel reset requires caller-evidenced fresh or in-process handed-over history; an explicitly authorized System Reset write is also available. External-select coordination, cross-process handover and automatic recovery are not implemented. |

## Backend status

The host libraries do not provide a system-wide ownership broker. .NET has an
optional persistent file guard for participating clients using the same
trusted file; it does not exclude other software or establish old-traffic or
board identity evidence. Rust's experimental in-process handover token does
not coordinate ownership or prove that old traffic is absent.

These are current documentation and investigation targets, not conformance pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery, INFO decoding and conservative report-declaration checks have fake-backed tests. The backend is HIDAPI-only (no sysfs reads or USB reset) and prefers the `hidapi` package's hidraw backend on Linux. Available bus type and interface metadata is inspected, but USB interface class and endpoint properties are not checked. On 2026-12-29, process-isolated HIDAPI 0.15.0 and 0.16.0 discovery cases passed on Linux 7.0.0-42, Python 3.14.4 and an identified Pico 2/RP2350 adapter without Output. Requests spanning several Output reports are rejected before preparation. | HIDAPI 0.15 or later is accepted with no version gate; C handles live in child processes. A separate diagnostic handle is used when a second open of the path succeeds; otherwise diagnostics fail fast while the owner is busy. On 2026-12-29, `i2cdetect -y 0` completed with the 0.15 libusb backend, and, after a firmware System Reset re-enumerated the adapter, three consecutive scans completed with the 0.15 hidraw backend on the RP2350 adapter. One earlier hidraw-backend scan ended with completion unknown and an inhibited channel; its cause was not established. Later the same day, `ohbp device reset` was accepted and the adapter re-enumerated, but the CLI correctly refused to confirm the restart: the flashed image reported session ID 2 before and after every boot, matching the earlier firmware scheme rather than the current source, which issues a new session ID on each boot. A subsequent scan on that image ended with completion unknown after an invalid response. These results need repeating after flashing the current firmware. External ownership remains required. | Interrupt Output/Input ordering, bus transactions with responding targets, suspend and reconnect still need current Linux/Pico evidence. |
| Python HIDAPI on Windows or macOS | Discovery and Feature information use a process-isolated handle. Opening is read-only by default; explicitly unverified bus I/O is allowed by the code, but endpoint and interface properties are not checked and real-platform bus operation is unverified. | Exclusivity and native ordering remain unverified | Unverified |
| .NET HidSharp / Linux hidraw | Candidate listing, report declaration checks and counted Linux x64/arm64 Feature reads implemented. The channel backend is HID-only (no usbfs, sysfs reads or USB reset); USB interface and endpoint properties are not checked by the bundled backend. An optional caller-supplied metadata policy exists, but no platform inspector or proven binding to the bundled backend is supplied. It permits single-frame Output only. | Feature calls have independent deadlines; one ordered Input reader and one outstanding Output write. External ownership remains required; hardware behavior unverified | Ordering, failure and post-reset rediscovery logic has fake-backed tests; Output/Input ordering, suspend and reconnect on hardware unverified |
| Rust HIDAPI / Linux | Discovery, report declaration checks and counted Feature reads implemented. The backend is HIDAPI-only (no direct USB access, sysfs reads or USB reset); USB interface and endpoint properties are not checked. The experimental channel backend permits single-frame Output only. | Separate Feature, Input and Output handles; one ordered Input reader and one outstanding Output write. External ownership remains required; hardware behavior unverified | Handoff, ordering and failure logic has fake-backed tests; Output/Input ordering, suspend and reconnect on hardware unverified |
