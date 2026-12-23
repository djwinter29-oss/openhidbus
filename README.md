# OpenHIDBus

OpenHIDBus proposes an open USB HID protocol for hardware-independent I²C and
SPI master communication. The goal is for an application to switch between
independently built adapters without learning a new vendor command set.

**Status: experimental proposal.** [OpenHIDBus Protocol (OHBP) 0.1 Draft](spec/OHBP-0.1.md)
is open for review, not a recognised USB standard or a stable production
interface. This repository contains design documents and initial test vectors.
There are no working host packages, firmware releases or verified platforms yet.

## How it would work

1. Find a candidate HID collection and confirm the protocol and version.
2. Discover the adapter's buses, speeds, features and transfer limits.
3. Submit a complete transaction, such as an I²C register write followed by
   a repeated START and read, or a full-duplex SPI exchange under one select.
4. Check the correlated result. A missing reply does not mean it is safe to retry.

USB report boundaries never define bus transaction boundaries. An adapter can
use a small fixed buffer and advertise its own limits. No particular MCU,
operating system, USB stack or programming language defines OHBP.

## Repository guide

| Path | Purpose |
| --- | --- |
| [spec/](spec/OHBP-0.1.md) | Proposed wire contract and open design questions |
| [Host API profile](spec/host-api.md) | Planned Python compatibility facades and .NET API mapping |
| [Host CLI proposal](docs/cli.md) | Planned Python-first `i2c-tools`-inspired CLI on top of the Python host library |
| [docs/](docs/architecture.md) | Layer boundaries, design trade-offs and [roadmap](docs/roadmap.md) |
| [schemas/](schemas/README.md) | Machine-readable fixture conventions |
| [tests/conformance/](tests/conformance/README.md) | Shared golden vectors and verification strategy |
| [host/rust/](host/rust/README.md), [host/python/](host/python/README.md), [host/dotnet/](host/dotnet/README.md) | Library plans targeting Windows, Linux and macOS |
| [firmware/rp2040/](firmware/rp2040/README.md) | RP2040/RP2350 reference design |
| [examples/](examples/README.md) | Worked protocol exchanges, not executable drivers |
| [.github/](.github/copilot-instructions.md) | Repository guidance for Copilot |

## Participate

Start with the [open questions](spec/OHBP-0.1.md#open-design-questions).
Independent decoder reviews and counterexamples are particularly useful.
See [contributing](CONTRIBUTING.md), the [code of conduct](CODE_OF_CONDUCT.md)
and [security reporting](SECURITY.md).

Licensed under [Apache-2.0](LICENSE).
