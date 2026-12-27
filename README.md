# OpenHIDBus

OpenHIDBus defines a vendor-neutral USB HID protocol for hardware-independent
I²C and SPI master communication. These are the supported interface families
in the unreleased version 1 specification. Other families require an explicit future
protocol revision. The goal is for an application to switch between
independently built adapters without learning a new vendor command set.

**Protocol status:** [OpenHIDBus Protocol v1](docs/reference/openhidbus-protocol.md)
is the unreleased normative wire specification. OHBP is not an official USB standard. See
[project status](docs/status.md) for implementation maturity and evidence.
This repository does not claim a released host package, reference firmware,
or verified hardware/OS compatibility. Its existing conformance corpus is
for an earlier 0.1-era design, not v1.

The v1 [I²C transfer specification](docs/reference/openhidbus-protocol.md#i²c-transfer)
includes optional count-prefixed reads (`read_count=0xffff`) and read-direction
probes (`write_count=0xffff`, `read_count=0`). The current Python host does not
implement these operations. Arbitrary multi-message sequences remain out of scope.

## Python host project

The [Python project](host/python/README.md) in `host/python/` is a pre-alpha,
PyPI-style package with two interfaces:

* An SMBus-style I²C library and a spidev-style SPI library, both using
  explicitly supplied channel providers.
* The `ohbp` command-line frontend, including i2c-tools-style I²C commands
  and spidev_test-style SPI transfers.

It also contains hardware-independent protocol codecs and pytest tests.
There is **no bundled HID backend, discovery, session management or released
package**, so it cannot communicate with USB adapters on its own. Some API
entry points are placeholders that raise an unsupported-operation error;
the package is not a drop-in replacement for `smbus2` or `spidev`. See the
[Python README](host/python/README.md) for the project layout, development
commands, examples and current limitations.

## How it would work

1. Find a candidate OHBP HID interface. Read adapter identity, firmware and
   channel counts from its [Device Identity report](docs/reference/openhidbus-protocol.md#device-identity-report-0x01) Feature report `0x01`.
2. Select the channel's report IDs: Feature `0x20 + 2i` and data
   `0x21 + 2i` for I²C channel `i`, `0x40 + 2i` and `0x41 + 2i` for SPI;
   the [report ID table](docs/reference/openhidbus-protocol.md#report-ids)
   lists them. Reset the channel, then read its INFO Feature report
   ([I²C](docs/reference/openhidbus-protocol.md#i²c-info),
   [SPI](docs/reference/openhidbus-protocol.md#spi-info)) for
   capabilities, the current clock and controller state.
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
| [Protocol reference](docs/reference/openhidbus-protocol.md) | Unreleased normative OHBP v1 wire specification |
| [Host reference](docs/reference/openhidbus-host.md), [device reference](docs/reference/openhidbus-device.md) | Informative implementation guidance for the v1 contract |
| [Conformance plan](docs/reference/openhidbus-conformance.md) | Draft v1 validation plan; not an executed conformance suite |
| [Wire examples](docs/wire-examples.md) | Informative byte-level discovery, I²C and SPI exchanges |
| [Device implementation guide](docs/device/implementation-guide.md) | Informative adapter implementation techniques |
| [Project status](docs/status.md) | Implementation maturity and version/release policy |
| [Host API mapping](docs/host/api-mapping.md) | Planned Python compatibility facades, .NET mapping and Rust-native API (informative) |
| [Host CLI proposal](docs/cli.md) | Planned Python-first `i2c-tools`-inspired CLI on top of the Python host library |
| [docs/](docs/architecture.md) | Layer boundaries, [design rationale](docs/design-rationale.md), trade-offs and [roadmap](docs/roadmap.md) |
| [schemas/](schemas/README.md) | Machine-readable fixture conventions |
| [tests/conformance/](tests/conformance/README.md) | Existing 0.1-era vectors and verification limits; not v1 evidence |
| [host/rust/](host/rust/README.md), [host/python/](host/python/README.md), [host/dotnet/](host/dotnet/README.md) | Host plans and early implementations; Python has hardware-free I²C, SPI and CLI foundations and .NET has a protocol codec |
| [firmware/rp2040/](firmware/rp2040/README.md) | RP2040/RP2350 reference design |
| [examples/](examples/README.md) | Worked protocol exchanges, not executable drivers |
| [.github/](.github/copilot-instructions.md) | Repository guidance for Copilot |

## Participate

Start with the [open questions](docs/open-questions.md)
or the [process for extending OHBP](docs/extending.md).
Independent decoder reviews and counterexamples are particularly useful.
See [contributing](CONTRIBUTING.md), the [code of conduct](CODE_OF_CONDUCT.md)
and [security reporting](SECURITY.md).

Licensed under [Apache-2.0](LICENSE).
