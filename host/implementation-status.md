# Host implementation status

This snapshot is separate from the [host architecture target](../docs/design/host-architecture.md).

## CLI status

Python provides the reference frontend, with a bounded I²C/SPI CLI and read-only
information on Linux. .NET and Rust currently provide read-only subsets. The
[shared CLI profile](cli-profile.md) is a target, not a claim of
complete implementation or drop-in i2c-tools or spidev_test compatibility.
It preserves library-owned transaction, safety and recovery boundaries.
Python uses unverified history, does not coordinate other processes and rejects
USB reset until adapter-wide SPI safety can be assessed. SPI use requires a
verified board-wide polarity mask and no-external-selects declaration.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](python/README.md) contains a pre-alpha library, direct HID support and fake-backed tests. Native I²C supports explicit seven-bit and capability-gated ten-bit addresses; the facade and CLI remain seven-bit. It is not a drop-in replacement. |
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
| Python HIDAPI on Linux | Candidate discovery, INFO decoding, conservative report-declaration checks and sysfs interface/endpoint checks have fake-backed tests | External ownership coordination is required; synchronous native calls may be unbounded | Not established for the current direct path |
| Python HIDAPI on Windows or macOS | Bus access requires a supported clock and validated report declarations; USB interface and endpoint properties are not checked | Exclusivity and wait behavior are unverified | Unverified |
| .NET HidSharp / Linux hidraw | Read-only candidate listing, report declaration checks and counted Linux x64/arm64 Feature reads implemented; USB interface and endpoint checks remain incomplete | Feature calls have independent deadlines; ownership is unverified | Unverified |
| .NET raw ioctl / Linux usbfs | Explicit USB path, report and active interface checks implemented | Claims the interface without detaching its kernel driver; hardware behavior unverified | Queue, ordering, halt and disconnect logic has fake-backed tests; suspend and reconnect on hardware unverified |
| Rust HIDAPI / Linux | Read-only discovery, report declaration checks and counted Feature reads implemented; endpoint checks remain incomplete | Unverified | Unverified |
| Rust nusb / Linux usbfs | Explicit USB path, report and active interface checks implemented | Claims the interface without detaching its kernel driver; hardware behavior unverified | Queue and ordering logic has fake-backed tests; suspend and reconnect on hardware unverified |
