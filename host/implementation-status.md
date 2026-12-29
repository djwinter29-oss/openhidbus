# Host implementation status

This snapshot is separate from the [host architecture target](../docs/design/host-architecture.md).

## CLI status

Python provides the reference frontend, with a bounded I²C/SPI CLI and read-only
information on Linux. .NET and Rust currently provide read-only subsets. The
[shared CLI profile](cli-profile.md) is a target, not a claim of
complete implementation or drop-in i2c-tools or spidev_test compatibility.
It preserves library-owned transaction, safety and recovery boundaries.
Python uses unverified history, does not coordinate other processes and
issues no OS-level USB reset; recovery uses the firmware System Reset. SPI use requires a
verified board-wide polarity mask and no-external-selects declaration.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](python/README.md) and [implementation snapshot](python/implementation-status.md) contain a pre-alpha library, direct HID support and fake-backed tests. Native I²C supports explicit seven-bit and capability-gated ten-bit addresses; the facade and CLI remain seven-bit. Explicit channel and System Reset APIs and a caller-supplied external-select coordinator are implemented with fail-closed evidence requirements. It is not a drop-in replacement. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](dotnet/README.md) has a historical codec, current-protocol codecs, a read-only HidSharp/Linux CLI path and experimental tracked I²C and automatic-select SPI APIs. Its explicit-path Linux usbfs backend uses raw ioctls and has not been hardware-validated. Feature calls have independent deadlines on one reserved worker; Linux resume observation revalidates before Output handoff. An explicitly authorized System Reset write and a verified-restart check enable channel reset. Fake-backed tests cover these paths. External-select coordination, cross-process handover, automatic recovery and `System.Device` adapters are not implemented. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](rust/README.md) has unpublished current-protocol codecs, Linux HIDAPI discovery/Feature access, a read-only CLI subset and experimental tracked I²C and automatic-select SPI APIs. Its explicit-path Linux usbfs backend uses `nusb` rather than HIDAPI writes and has not been hardware-validated. Channel reset requires caller-evidenced fresh or in-process handed-over history; an explicitly authorized System Reset write is also available. External-select coordination, cross-process handover and automatic recovery are not implemented. |

## Backend status

The host libraries do not provide a cross-process ownership broker. Rust's
experimental in-process handover token does not coordinate ownership or
prove that old traffic is absent.

These are current documentation and investigation targets, not conformance pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery, INFO decoding and conservative report-declaration checks have fake-backed tests. The backend is HIDAPI-only (no sysfs reads or USB reset) and prefers the `hidapi` package's hidraw backend on Linux; USB interface and endpoint properties are not checked. On 2026-12-29, process-isolated HIDAPI 0.15.0 and 0.16.0 discovery cases passed on Linux 7.0.0-42, Python 3.14.4 and an identified Pico 2/RP2350 adapter without Output. Direct admission permits single-frame Output only. | Admitted HIDAPI 0.15 and 0.16 C handles live in child processes. HIDAPI 0.16 uses a separate diagnostic handle; 0.15 diagnostics fail fast while the owner is busy. On 2026-12-29, `i2cdetect -y 0` completed with the 0.15 libusb backend, and, after a firmware System Reset re-enumerated the adapter, three consecutive scans completed with the 0.15 hidraw backend on the RP2350 adapter. One earlier hidraw-backend scan ended with completion unknown and an inhibited channel; its cause was not established. Preferring 0.16 for a uniform process-owned diagnostic handle remains advisory; 0.15 is admitted. External ownership remains required. | Interrupt Output/Input ordering, bus transactions with responding targets, suspend and reconnect still need current Linux/Pico evidence. |
| Python HIDAPI on Windows or macOS | Discovery and Feature information use a process-isolated handle; direct bus access is rejected because endpoint and interface evidence is unavailable | Exclusivity and native ordering remain unverified | Unverified |
| .NET HidSharp / Linux hidraw | Read-only candidate listing, report declaration checks and counted Linux x64/arm64 Feature reads implemented; USB interface and endpoint checks remain incomplete | Feature calls have independent deadlines; ownership is unverified | Unverified |
| .NET raw ioctl / Linux usbfs | Explicit USB path, report and active interface checks implemented | Claims the interface without detaching its kernel driver; hardware behavior unverified | Queue, ordering, halt and disconnect logic has fake-backed tests; suspend and reconnect on hardware unverified |
| Rust HIDAPI / Linux | Read-only discovery, report declaration checks and counted Feature reads implemented; endpoint checks remain incomplete | Unverified | Unverified |
| Rust nusb / Linux usbfs | Explicit USB path, report and active interface checks implemented | Claims the interface without detaching its kernel driver; hardware behavior unverified | Queue and ordering logic has fake-backed tests; suspend and reconnect on hardware unverified |
