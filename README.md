# OpenHIDBus

OpenHIDBus defines a vendor-neutral USB HID protocol for hardware-independent
I²C and SPI master communication. These are the supported interface families
in the specification. Other families require an explicit future
protocol revision. The goal is for an application to switch between
independently built adapters without learning a new vendor command set.

**Protocol status:** [OpenHIDBus Protocol](docs/reference/openhidbus-protocol.md)
is the released, normative wire specification. OHBP is not an official USB standard.
This repository does not claim a released host package, reference firmware,
or verified hardware/OS compatibility. Its existing conformance corpus is
for an earlier design, not the current protocol.

The [I²C transfer specification](docs/reference/openhidbus-protocol.md#i²c-transfer)
includes optional count-prefixed reads (`read_count=0xffff`) and read-direction
probes (`write_count=0xffff`, `read_count=0`). The Python host implements these
forms when the adapter advertises the required capabilities. Arbitrary
multi-message sequences remain out of scope.

## Release policy

The protocol, host libraries, CLI and device firmware are released together.
Development targets the current release: the project does not promise backward
compatibility with earlier OpenHIDBus releases or require compatibility checks
against them. Releases may contain breaking changes; do not assume components
from different releases interoperate. This policy does not replace validation
of the current protocol, target-platform testing, or stated interoperability
with third-party APIs.

The protocol reference carries the protocol release tag at its beginning;
other documentation refers to the current protocol without a release label.
Wire identifiers and field values remain defined by the protocol.

## Host operation

Hosts use validated current channel settings unless the caller requests a
change. Ordinary differences from earlier settings are not bus faults.
Report bus failures and appropriate operator actions; suggest a reset only
when it is safe and supported, never automatically reset or replay work.
See the [shared host policy](docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
for protocol preparation, uncertainty and recovery boundaries.

## Python host project

The [Python project](host/python/README.md) in `host/python/` is a
PyPI-style package with two interfaces:

* An SMBus-style I²C library and a spidev-style SPI library that open bus
  numbers on the connected adapter or wrap explicit channel objects.
* The `ohbp` command-line frontend, including i2c-tools-style I²C commands
  and spidev_test-style SPI transfers.

It includes hardware-independent protocol codecs, pytest tests, and an
optional HIDAPI backend for adapter discovery and direct sessions. Library
sessions open read-only by default; CLI bus commands enable direct I/O without
resetting the adapter or proving prior traffic is absent. The Python host is a
HID wrapper and does not reset USB itself; `ohbp device reset` requests the
firmware System Reset, which re-enumerates the adapter. Users must prevent other
software, including WebHID clients, from accessing the same adapter while it is
in use; the library cannot guarantee this. Users must also accept the documented
stale-traffic risks when a clean boundary is not established.
There is no released package or claimed
hardware conformance. Some API entry points raise an unsupported-operation
error; the package is not a drop-in replacement for `smbus2` or `spidev`. See the
[Python README](host/python/README.md) for installation, examples and
compatibility, and the [development guide](host/python/DEVELOPMENT.md) for the
project layout and development commands.

## How it would work

1. Find a candidate OHBP HID interface. Read adapter identity, firmware and
   channel counts from its [Device Identity report](docs/reference/openhidbus-protocol.md#device-identity-report-0x01) Feature report `0x01`.
2. Select the channel's report IDs: Feature `0x20 + 2i` and data
   `0x21 + 2i` for I²C channel `i`, `0x40 + 2i` and `0x41 + 2i` for SPI;
   the [report ID table](docs/reference/openhidbus-protocol.md#report-ids)
   lists them. Read the channel's INFO Feature report
   ([I²C](docs/reference/openhidbus-protocol.md#i²c-info),
   [SPI](docs/reference/openhidbus-protocol.md#spi-info)) for
   capabilities, the current clock and controller state. Check that
   [System Reset](docs/reference/openhidbus-protocol.md#system-reset-report-0x02)
   reports `Ready`, then prepare the channel as required by its state and
   requested operation. The full order is in
   [Discovery](docs/reference/openhidbus-protocol.md#discovery).
3. Submit a complete transaction, such as an I²C register write followed by
   a repeated START and read, or a full-duplex SPI exchange under one select.
4. Check the correlated result. A missing reply does not mean it is safe to retry.

USB report boundaries never define bus transaction boundaries. Each
independent controller has its own report ID and request state on the
adapter's single HID interface, so separate controllers can execute bus
operations concurrently. An adapter can use a small fixed buffer
and advertise its own limits. No particular MCU, operating system, USB stack
or programming language defines OHBP.

## Repository guide

| Path | Purpose |
| --- | --- |
| [Protocol reference](docs/reference/openhidbus-protocol.md) | Normative OHBP wire specification |
| [Host reference](docs/reference/openhidbus-host.md), [device reference](docs/reference/openhidbus-device.md) | Informative implementation guidance for the current contract |
| [Conformance plan](docs/reference/openhidbus-conformance.md) | Current test scenarios and how to record results; not an executed conformance suite |
| [Device architecture](docs/design/device-architecture.md) | Vendor-neutral device design, implementation boundaries and Pico firmware mapping |
| [Shared host architecture](docs/design/host-architecture.md) | Common host-library design, language APIs and CLI design (informative) |
| [Architecture overview](docs/design/architecture.md) | Layer boundaries, design choices and trade-offs |
| [schemas/](schemas/README.md) | Machine-readable fixture conventions |
| [tests/conformance/](tests/conformance/README.md) | Historical vectors and verification limits; not evidence for the current contract |
| [host/rust/](host/rust/README.md), [host/python/](host/python/README.md), [host/dotnet/](host/dotnet/README.md) | Host plans and early implementations; Python has hardware-free I²C, SPI and CLI foundations and .NET has a protocol codec |
| [firmware/](firmware/README.md) | RP2040/RP2350 reference firmware and build instructions |
| [tools/](tools/) | Firmware build and load scripts, and firmware and Python host validation scripts |
| [GitHub Actions guide](docs/tests/github-actions.md) | PR Check and Release workflows, what each job checks and how to run them |
| [.github/](.github/copilot-instructions.md) | Repository guidance for Copilot |

## Participate

Start with the [protocol reference](docs/reference/openhidbus-protocol.md) and the
[conformance plan](docs/reference/openhidbus-conformance.md). Independent decoder
reviews and counterexamples are particularly useful.
See [contributing](CONTRIBUTING.md), the [code of conduct](CODE_OF_CONDUCT.md)
and [security reporting](SECURITY.md).

Copyright 2026 Ji Dong.

Licensed under [Apache-2.0](LICENSE).
