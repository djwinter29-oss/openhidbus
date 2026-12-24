# OpenHIDBus

OpenHIDBus proposes an open USB HID protocol for hardware-independent I²C and
SPI master communication as its first supported interface families. The
architecture may be extended to other interfaces through explicit protocol
revisions. The goal is for an application to switch between independently
built adapters without learning a new vendor command set.

**Project status:** [OpenHIDBus Protocol](spec/openhidbus-protocol.md) is
the normative reference for the current design. OpenHIDBus is not a recognised
USB standard or a stable production interface; see [project status](docs/status.md)
for implementation and release readiness. This repository contains design
documents and initial test vectors.
There are no working host packages, firmware releases or verified platforms yet.

## How it would work

1. Find a candidate OHBP HID interface. Read adapter identity, firmware and
   channel counts from its [Device Identity report](spec/openhidbus-protocol.md#device-identity-report-0x01) Feature report `0x01`.
2. Select the channel's report IDs: Feature `0x20 + 2i` and data
   `0x21 + 2i` for I²C channel `i`, `0x40 + 2i` and `0x41 + 2i` for SPI;
   the [report ID table](spec/openhidbus-protocol.md#report-id-allocation)
   lists them. Reset the channel, then read its INFO Feature report
   ([I²C](spec/openhidbus-protocol.md#i²c-info-capabilities),
   [SPI](spec/openhidbus-protocol.md#spi-info-capabilities)) for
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
| [spec/](spec/openhidbus-protocol.md) | Normative contract: the [protocol](spec/openhidbus-protocol.md) with its [I²C](spec/openhidbus-protocol.md#i²c-channels) and [SPI](spec/openhidbus-protocol.md#spi-channels) channels and [section ownership](spec/openhidbus-protocol.md#specification-and-ownership), the [host reference](spec/openhidbus-host.md), the [device reference](spec/openhidbus-device.md) and the [conformance vector rules](spec/openhidbus-conformance.md) |
| [Wire examples](docs/wire-examples.md) | Informative byte-level discovery, I²C and SPI exchanges |
| [Device implementation guide](docs/device/implementation-guide.md) | Informative adapter implementation techniques |
| [Project status](docs/status.md) | Implementation maturity and version/release policy |
| [Host API mapping](docs/host/api-mapping.md) | Planned Python compatibility facades, .NET mapping and Rust-native API (informative) |
| [Host CLI proposal](docs/cli.md) | Planned Python-first `i2c-tools`-inspired CLI on top of the Python host library |
| [docs/](docs/architecture.md) | Layer boundaries, [design rationale](docs/design-rationale.md), trade-offs and [roadmap](docs/roadmap.md) |
| [schemas/](schemas/README.md) | Machine-readable fixture conventions |
| [tests/conformance/](tests/conformance/README.md) | Shared golden vectors and verification strategy |
| [host/rust/](host/rust/README.md), [host/python/](host/python/README.md), [host/dotnet/](host/dotnet/README.md) | Library plans targeting Windows, Linux and macOS; .NET has a hardware-free protocol codec |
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
