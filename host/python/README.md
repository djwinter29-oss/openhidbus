# OpenHIDBus Python host (pre-alpha)

This directory contains a PyPI-style Python project with SMBus-style I²C and
spidev-style SPI APIs, an `ohbp` command-line frontend, and hardware-independent OHBP v1
Device Identity, I²C INFO, transfer-message and framing codecs. The package is
**not yet usable with USB hardware on its own**: it has no HID backend,
discovery, session management, or built-in channel provider. It is not a
released package or an `smbus2` / `spidev` drop-in replacement. The API may
change before release.

The [OHBP v1 specification](../../docs/reference/openhidbus-protocol.md#i²c-transfer)
defines optional count-prefixed I²C reads and read-direction probes. The Python
SMBus facade implements `read_block_data` and `read_quick` when the supplied
channel advertises the corresponding features and provides those operations.

The [protocol](../../docs/reference/openhidbus-protocol.md) defines the wire
contract; the [host reference](../../docs/reference/openhidbus-host.md)
describes host handling. The
[API mapping](../../docs/host/api-mapping.md) and [CLI](../../docs/cli.md)
describe longer-term proposals, not features already implemented here.

## Project outline

| Component | Current scope |
| --- | --- |
| Python library | SMBus-style I²C and spidev-style SPI facades over explicitly supplied channels; optional v1 I²C sentinel forms are capability-gated |
| CLI | `ohbp` provides i2c-tools-style I²C and spidev_test-style SPI commands, plus the existing commands, through a trusted external provider |
| Protocol | Shared stream headers, HID report framing and Device Identity; I²C codecs live with the I²C API |
| Tests | pytest tests using fake channels; no USB device or native HID library is required |
| Packaging | `pyproject.toml` defines the package, Python requirement, test extra and `ohbp` entry point; a future PyPI release is planned |

The CLI calls the library rather than implementing transactions itself. The
library uses provider-supplied channels; the protocol codecs can be used
independently of a native HID backend. An external provider remains responsible
for USB access, channel ownership and safe session handling.

The I²C and SPI packages share channel interfaces, capabilities, input
validation and a bus-specific API facade (`SMBus` or `SpiDev`). I²C additionally
has an `I2cMessage` type and I²C-specific INFO and transfer codecs in its
package. SPI has no corresponding message-object API or in-library SPI codecs.

```text
host/python/
├── pyproject.toml              Package, test and CLI configuration
├── MANIFEST.in                 Source-distribution test files
├── src/openhidbus/
│   ├── i2c/
│   │   ├── capabilities.py
│   │   ├── channel.py
│   │   ├── info.py              I²C INFO codec
│   │   ├── message.py
│   │   ├── smbus.py            SMBus API facade
│   │   ├── transfer.py         I²C transfer codec
│   │   └── validation.py
│   ├── spi/
│   │   ├── capabilities.py
│   │   ├── channel.py
│   │   ├── spidev.py           spidev-style API facade
│   │   └── validation.py
│   ├── protocol/
│   │   ├── hid.py              HID report normalization, framing and reassembly
│   │   ├── stream.py           Shared channel-stream message header
│   │   ├── identity.py         Device Identity codec
│   │   └── framing.py          Compatibility re-export for older imports
│   ├── cli/                    CLI parsing, provider loading and execution
│   ├── errors.py               Public error types
│   └── py.typed                Type information marker
└── tests/
    ├── i2c/                    I²C facade and bus-codec tests
    ├── spi/                    SPI facade tests and fake channel
    ├── protocol/               HID, stream and identity codec tests
    ├── cli/                    CLI tests
    └── test_imports.py          Public import tests
```

## Development

Python 3.10 or later is required. From this directory:

```sh
python -m pip install -e '.[test]'
python -m pytest
python -m build
```

`build` is a separate development tool, not a runtime dependency. The
package has no native runtime dependencies. The Python versions and OSes
covered by a release must be verified before publishing.

Public API types are also exported from `openhidbus`. HID report framing lives
in `openhidbus.protocol.hid`, the shared 10-byte channel message header in
`openhidbus.protocol.stream`, Device Identity in
`openhidbus.protocol.identity`, and I²C-specific codecs in
`openhidbus.i2c`. `openhidbus.protocol.framing` remains as a
compatibility re-export for the earlier HID framing import path.

## I²C library

`SMBus` accepts an already-open `I2cChannel` supplied by a separate provider;
it owns that channel and closes it on context exit. It provides byte, word,
and fixed-length I²C block methods, plus raw `read`, `write`, and `write_read`
methods. `I2cMessage` (also exported as `i2c_msg`) and `i2c_rdwr` support
one read, one write, or one same-address write followed by a read. Register
reads are single combined transfers, and word data uses SMBus little-endian
order. An explicit `write_quick` is the only address
probe. Seven-bit addresses outside `0x08..0x77`, unsupported combined
transfers and out-of-limit requests are rejected before submission. No
operation is split or retried.

```python
from openhidbus import SMBus
from my_channel_provider import open_channel  # Not supplied by this project.

with SMBus(open_channel("explicit-adapter-selector", 0)) as bus:
    value = bus.read_byte_data(0x50, 0x10)
    bus.write_word_data(0x50, 0x12, 0x1234)
```

`read_block_data` maps one command-byte write to an OHBP count-prefixed read;
it returns the data bytes without Count. It raises
`SMBusBlockLengthError` for a valid result longer than SMBus's 32-byte limit,
preserving both Count and data. `read_quick` performs an explicit
read-direction probe. Neither method substitutes another operation when its
capability is absent. `SMBusBlockLengthError` is raised after a successful bus
operation and does not invalidate the channel.

The following entry points exist for API shape but raise
`UnsupportedOperationError` without bus activity:

* `open`, and `SMBus` construction with an integer or path selector: logical
  bus routing is not implemented. `SMBus()` creates an unbound instance;
  operations requiring a channel fail until routing exists.
* `process_call`, `write_block_data`, and `block_process_call`.
* `enable_pec`, reading or setting `pec`, and reading `funcs`.

The `i2c_msg` name aliases this project's `I2cMessage`; it does not provide
the upstream type's full interface. This project does not provide the
`smbus2` import name, ten-bit addresses, host-notify semantics, or a hardware
backend. `force=True` is unsupported. Fixed block lengths are limited to
1–32 bytes and to the provider's advertised limits.

`DeviceError` exposes the peer status, confirmed write count (which can be
`0xffff` when unknown), and reliable partial read data. `TransportError` and
`CompletionUnknownError` are distinct from local validation and device errors.
A `COUNT_ERROR` is surfaced as `DeviceError` with the received Count byte.
`UnsupportedOperationError` is also a built-in `NotImplementedError`, so
callers may catch either the package-specific type or Python's standard
not-implemented exception.
A transport failure invalidates the channel: reopening a handle does not prove
the prior operation was rolled back or that stale traffic is excluded.

## SPI library

`SpiDev` owns an already-open `SpiChannel` from an external provider and an
explicit chip-select number. Set a speed ceiling before the first transfer.
The provider applies and verifies the clock as part of the serialized exchange.

```python
from openhidbus import SpiDev
from my_channel_provider import open_spi_channel  # Not supplied here.

with SpiDev(open_spi_channel("explicit-adapter-selector", 0), 0) as spi:
    spi.mode = 0
    spi.max_speed_hz = 1_000_000
    result = spi.xfer2([0x9f, 0x00])
    actual_hz = spi.committed_speed_hz
```

`xfer`, `xfer2`, and `xfer3` each perform one full-duplex exchange;
`readbytes` uses fill byte `00` and `writebytes` / `writebytes2` write only.
Requests exceeding advertised limits are rejected, never split. Modes,
bit order, and the expected fixed chip-select polarity are checked against
capabilities. Only 8-bit words and zero delay are supported. Set `cshigh`
to `True` for an advertised active-high select. Unsupported settings such as
`no_cs`, `threewire`, `loop`, `read0`, and `mosi_idle_low` raise
`UnsupportedOperationError` on both read and assignment.

`max_speed_hz` sets the ceiling for subsequent operations; a nonzero
per-transfer speed overrides it for that exchange only. The property reads
the last committed rate after a successful exchange, or the requested
ceiling before one. `committed_speed_hz` is `None` until an exchange succeeds.
`SpiDev()` creates an unbound instance, and `open` and `open_path` are
placeholders that raise `UnsupportedOperationError` without touching an
injected channel. There is no logical routing, `spidev` import, or built-in
USB provider; this is a similar API, not source compatibility with upstream.

## CLI

The CLI calls the same library. It requires an explicitly named **trusted**
Python module and factory; importing that module executes its code. No provider
is bundled. An I²C provider factory has the signature
`open_channel(device: str, channel: int) -> I2cChannel`. The `I2CBUS`
positional argument below selects the OHBP channel number, not a Linux
`/dev/i2c-*` device. `--device` selects the adapter as understood by the
provider.

The `i2cget`, `i2cset`, and `i2ctransfer` subcommands use familiar
positional arguments. They ask for confirmation before opening the provider;
`-y` skips the prompt and should be used only when the operation is intended.
Accessing a peripheral can change its state, even for a read.

```sh
ohbp --backend my_channel_provider:open_channel i2cget \
  --device adapter-selector -y 0 0x50 0x10
ohbp --backend my_channel_provider:open_channel i2cset \
  --device adapter-selector -y 0 0x50 0x10 0xab
ohbp --backend my_channel_provider:open_channel i2ctransfer \
  --device adapter-selector -y 0 w1@0x50 0x10 r2
```

`i2cget` supports a raw byte read, register byte (`b`, the default), word
(`w`), and fixed-length I²C block (`i`, length 1–32, default 32) reads.
`i2cset` supports a short write with no value or mode `c`, register byte
(`b`, the default when a value is present), word (`w`), and I²C block (`i`)
writes. Words use SMBus little-endian order. `i2ctransfer` supports one read,
one write, or one write followed by a read at the same address. Each write
descriptor must be followed by exactly its specified number of explicit
byte values. The first descriptor requires an address; a subsequent
descriptor may omit it to reuse that address. Read results are printed as
space-separated `0x`-prefixed bytes; `i2cget` byte and word results are
printed as a single `0x`-prefixed value.

This is a subset, not a drop-in replacement for i2c-tools: Linux bus names,
device scans, `i2cdetect`, `i2cdump`, force access (`-f`), reserved
addresses (`-a`), PEC, SMBus block modes, read-back (`-r`), masks (`-m`),
binary output (`-b`), write-data suffixes and arbitrary message sequences
are not supported. Unsupported requests fail without bus I/O; no transaction
is split or retried.

For SPI, `spidev_test` accepts a subset of the Linux utility's options:

```sh
ohbp --backend my_channel_provider:open_spi_channel spidev_test \
  -D adapter-selector --channel 0 --cs 0 -s 1000000 -p '\x9f\x00'
```

`-D` selects an adapter through the provider, **not** a Linux spidev device
node. `--channel` and `--cs` identify the OHBP channel and select line. Unlike
Linux `spidev_test`, the adapter, channel, select, speed (`-s` / `--speed`)
and payload (`-p`) are required: the CLI does not send a default test
pattern. `-p` accepts literal text and `\xHH` byte escapes; quote the argument
to prevent the shell from interpreting it.

Mode defaults to 0; `-H` / `--cpha` and `-O` / `--cpol` set its phase
and polarity bits. Alternatively, `--mode 0` through `--mode 3` explicitly
selects a mode and cannot be combined with those flags. `-L` / `--lsb`
requests LSB-first and `-C` / `--cs-high` expects an active-high select;
both are checked against the channel capabilities. `-b` / `--bpw` accepts
only 8, and `-d` / `--delay` and `-w` / `--word-delay` accept only 0.
The speed is a ceiling; the committed clock is printed to stderr. By default
received bytes are printed as lowercase hexadecimal on stdout; `-v` /
`--verbose` explicitly prints the transmitted and received bytes instead.

This is not a drop-in replacement for Linux `spidev_test` or `spi-tools`.
File input/output, automatic test patterns, loopback, three-wire, no-CS,
ready, multi-lane, repeated transfers and nonzero delays are unsupported.
Requests exceeding advertised limits fail rather than being split, and failed
operations are not retried.

The original explicit-option I²C commands remain available, as does SPI:

```sh
ohbp --backend my_channel_provider:open_channel i2c read \
  --device adapter-selector --channel 0 --address 0x50 --length 2
ohbp --backend my_channel_provider:open_channel i2c write \
  --device adapter-selector --channel 0 --address 0x50 --data 10ab
ohbp --backend my_channel_provider:open_channel i2c write-read \
  --device adapter-selector --channel 0 --address 0x50 --data 10 --length 2
ohbp --backend my_channel_provider:open_spi_channel spi transfer \
  --device adapter-selector --channel 0 --cs 0 --mode 0 \
  --max-speed 1000000 --tx 9f00
```

The original I²C commands and SPI transfer print lowercase hexadecimal bytes
without prefixes to stdout; SPI also prints the committed `clock_hz` to
stderr. `--lsb-first` and `--cs-high` select the corresponding advertised
settings. Parser errors exit 2; device, transport, capability, validation,
and declined-confirmation errors exit 1. No discovery, peripheral scan,
automatic reset, or implicit retry is performed.

## Provider obligations

`I2cChannel` is an integration boundary, not a USB implementation or a
conformance guarantee. A provider must establish exclusive ownership and a
clean channel, validate Device Identity, descriptor and INFO reports, enforce
channel state and clock, correlate responses, preserve partial progress, and
handle finite deadlines as specified by the host reference. It must serialize
operations sharing a channel, controller or physical bus, and implement
`invalidate()` so all users of a failed channel stop using it until the
documented new-session and stale-traffic requirements are satisfied. It must
implement `transfer_counted()` and `probe_read()` according to the v1
sentinel forms when advertising those capabilities, return validated
`I2cTransferResult` values, raise the appropriate errors, and never retry a
potentially executed operation.
The application is responsible for trusting and configuring its provider.

`SpiChannel` has the same ownership and recovery obligations. Its `exchange`
must serialize clock setup and exchange against other users, validate the
clock response and INFO before bus activity, and preserve a single chip-select
interval. It returns `SpiExchangeResult` with the verified clock and received
bytes. It performs read-only exchanges with zero fill and full-duplex
exchanges when both directions are nonempty. The SPI factory has the signature
`open_spi_channel(device: str, channel: int) -> SpiChannel`.

Providers can use `DeviceIdentity.from_report`, `I2cInfo.from_report`,
`openhidbus.i2c.I2cTransfer`,
`openhidbus.protocol.stream`, and `openhidbus.protocol.hid` for implemented
v1 byte handling. They do not establish descriptor validity,
ownership, a clean session, clock state, or safe response delivery. A response
reassembly or correlation failure must invalidate the affected channel, and
raw error statuses still require the recovery described in the host reference.

An `I2cChannel` provider exposes `transfer_counted()` and `probe_read()` as
part of its typed interface. It must not advertise either capability unless
it implements the corresponding v1 operation. Unsupported operations must
raise `UnsupportedOperationError` rather than emulate a different transaction.

The tests use fakes and do not establish HID, OS, firmware, hardware, or v1
conformance. The repository's existing shared vectors target the earlier
0.1-era design and are not v1 conformance evidence.
