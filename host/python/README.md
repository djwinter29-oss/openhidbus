# OpenHIDBus Python host (pre-alpha)

This directory contains a PyPI-style Python project with SMBus-style I²C and
spidev-style SPI APIs, an `ohbp` command-line frontend, and hardware-independent OHBP v1
Device Identity, I²C INFO, transfer-message and framing codecs. The package is
**not yet usable with USB hardware on its own**: it has no HID backend,
discovery, session management, or built-in channel provider. It is not a
released package or an `smbus2` / `spidev` drop-in replacement. The API may
change before release.

The [protocol](../../docs/reference/openhidbus-protocol.md) defines the wire
contract; the [host reference](../../docs/reference/openhidbus-host.md)
describes host handling. The
[API mapping](../../docs/host/api-mapping.md) and [CLI](../../docs/cli.md)
describe longer-term proposals, not features already implemented here.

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

The code is organized by responsibility:

| Path | Purpose |
| --- | --- |
| `src/openhidbus/i2c/` | Channel interface, capabilities, message phases and SMBus-style operations |
| `src/openhidbus/spi/` | Channel interface, capabilities and spidev-style operations |
| `src/openhidbus/protocol/` | Hardware-independent identity and framing codecs |
| `src/openhidbus/protocol/i2c/` | I²C INFO and transfer wire codecs |
| `src/openhidbus/cli/` | CLI argument parsing, provider loading and command execution |
| `tests/i2c/`, `tests/spi/`, `tests/protocol/`, `tests/cli/` | Tests following the corresponding source layers |

Public API types are also exported from `openhidbus`. Identity and framing
codecs live in `openhidbus.protocol`; I²C codecs live in
`openhidbus.protocol.i2c`. Code importing the earlier
`openhidbus.protocol.i2c_info` or `openhidbus.protocol.i2c_transfer` modules
must update its imports to `openhidbus.protocol.i2c.info` or
`openhidbus.protocol.i2c.transfer`, respectively.

## I²C library

`SMBus` accepts an already-open `I2cChannel` supplied by a separate provider;
it owns that channel and closes it on context exit. It provides byte, word,
and fixed-length I²C block methods, plus raw `read`, `write`, and `write_read`
methods. `I2cMessage` and `i2c_rdwr` support one read, one write, or one
same-address write followed by a read. Register reads are single combined transfers, and word data uses
SMBus little-endian order. An explicit `write_quick` is the only address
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

This does not provide the `smbus2` import name or its `i2c_msg` type, logical
bus routing, variable-length
SMBus block transfers, PEC, ten-bit addresses, or a hardware backend.
`force=True` is unsupported. Fixed block lengths are limited to 1–32 bytes
and to the provider's advertised limits.

`DeviceError` exposes the peer status, confirmed write count (which can be
`0xffff` when unknown), and reliable partial read data. `TransportError` and
`CompletionUnknownError` are distinct from local validation and device errors.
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
`no_cs`, `threewire`, `loop`, `read0`, and `mosi_idle_low` cannot be set.

`max_speed_hz` sets the ceiling for subsequent operations; a nonzero
per-transfer speed overrides it for that exchange only. The property reads
the last committed rate after a successful exchange, or the requested
ceiling before one. `committed_speed_hz` is `None` until an exchange succeeds.
There is no `spidev` import, `open`/`open_path` routing, or built-in USB
provider; this is a similar API, not source compatibility with upstream.

## CLI

The CLI calls the same library. It requires an explicitly named **trusted**
Python module and factory; importing that module executes its code. No provider
is bundled. A provider factory has the signature
`open_channel(device: str, channel: int) -> I2cChannel`.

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

SPI transfers and I²C reads print lowercase hexadecimal bytes to stdout; SPI
also prints the committed `clock_hz` to stderr. `--lsb-first` and `--cs-high`
select the corresponding advertised settings. Argument errors exit 2; device,
transport, capability, and validation errors exit 1. No discovery, peripheral
scan, automatic reset, or implicit retry is performed.

## Provider obligations

`I2cChannel` is an integration boundary, not a USB implementation or a
conformance guarantee. A provider must establish exclusive ownership and a
clean channel, validate Device Identity, descriptor and INFO reports, enforce
channel state and clock, correlate responses, preserve partial progress, and
handle finite deadlines as specified by the host reference. It must serialize
operations sharing a channel, controller or physical bus, and implement
`invalidate()` so all users of a failed channel stop using it until the
documented new-session and stale-traffic requirements are satisfied. It must
raise the appropriate errors and never retry a potentially executed operation.
The application is responsible for trusting and configuring its provider.

`SpiChannel` has the same ownership and recovery obligations. Its `exchange`
must serialize clock setup and exchange against other users, validate the
clock response and INFO before bus activity, and preserve a single chip-select
interval. It returns `SpiExchangeResult` with the verified clock and received
bytes. It performs read-only exchanges with zero fill and full-duplex
exchanges when both directions are nonempty. The SPI factory has the signature
`open_spi_channel(device: str, channel: int) -> SpiChannel`.

Providers can use `DeviceIdentity.from_report`, `I2cInfo.from_report`,
`openhidbus.protocol.i2c.I2cTransfer` and
`openhidbus.protocol.framing` for the
implemented v1 byte handling. They do not establish descriptor validity,
ownership, a clean session, clock state, or safe response delivery. A response
reassembly or correlation failure must invalidate the affected channel, and
raw error statuses still require the recovery described in the host reference.

The tests use fakes and do not establish HID, OS, firmware, hardware, or v1
conformance. The repository's existing shared vectors target the earlier
0.1-era design and are not v1 conformance evidence.
