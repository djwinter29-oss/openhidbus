# OHBP host API mapping

> Proposal only; this mapping has not been reviewed or validated against the
> unreleased v1 specification.

This document describes the **planned** host library APIs. It is
informative: it adds no wire requirement, cannot relax the
[host reference](../reference/openhidbus-host.md)
and does not override the
[protocol specification](../reference/openhidbus-protocol.md). No
drop-in implementation of these APIs or compatibility test exists yet. The
[initial Python project](../../host/python/README.md) provides non-drop-in
SMBus-style and spidev-style subsets over separately supplied channel providers,
not a HID backend. Where this
document says MUST, it states the planned library contract, which a library adopts by
claiming a profile; wire conformance does not depend on it.

The planned host has two user-facing layers: these language-specific
libraries, then a Python-first reference CLI that calls the Python library.
The [CLI proposal](../cli.md) defines the separate command-line
contract; CLI code MUST NOT duplicate protocol or transport logic.

Each library enumerates one channel per `DeviceInfo` or selector;
entries for channels of one adapter share its single HID interface, and
the library demultiplexes Input reports by report ID to the owning
channel session. Sessions for independent channels MUST be usable
concurrently; each permits one outstanding request.

Every library implements the required host behaviour unchanged. In API terms it:

* exposes the adapter identifier, report ID, bus type, channel ID,
  firmware version (or unavailable), selected protocol version, I²C
  `topology` separately;
* derives report IDs from the Device Identity counts, never from
  enumeration order or the USB interface number, and rejects ambiguous
  adapter matches;
* caches validated identity and capabilities per open session and keeps
  live clock and readiness per channel, following
  [channel preparation](../reference/openhidbus-host.md#preparing-a-channel);
* invalidates a session after uncertain completion, treats unknown prior
  ownership as unclean and recovers with the
  [recovery guidance](../reference/openhidbus-host.md#recovery) without disturbing
  sibling sessions;
* treats a DUPLICATE it did not knowingly cause as uncertain completion,
  never a cue to resend;
* reports STALE_EPOCH as an ownership error and resets before the next
  request, without resubmitting;
* reports the [recovery guidance](../reference/openhidbus-host.md#recovery) conditions as distinct
  errors and never resets the USB device automatically.

## Python compatibility goal

The goal is that an application using the supported `smbus2` and `spidev`
API profiles can run without source changes when its environment selects
the OpenHIDBus compatibility distribution and configures the adapter route.
The distribution will provide the import names `smbus2` and `spidev`.
Applications keep their existing imports and call sites; deployment selects
the HID adapter separately.

This is a bounded compatibility goal, not a claim that every application
using every `smbus2` or `spidev` feature will work unchanged. The support
matrix below is the contract. Calls outside it MUST fail explicitly before
bus activity; they MUST NOT appear to succeed or silently change bus
semantics. The first implementation MUST pin the upstream API versions
against which it tests source compatibility.

The existing constructor and open calls remain unchanged. Their integer or
path arguments are **logical selectors**, resolved by an explicit host-side
route configuration to a HID adapter, OHBP bus and, for SPI, chip select.
They do not assert that a Linux bus number or device node exists on the
current OS. For example, the route for `SMBus(1)` may identify one adapter
by its USB serial string and select that adapter's I²C controller.
`open_path` and path-valued `SMBus` selectors resolve through the same
configuration; arbitrary OS device paths are not interpreted as HID paths.
Each configured I²C or SPI selector resolves to one channel of an
adapter. Applications may open independent channels and use them
concurrently; calls sharing one channel remain serialized.

If a selector is ambiguous, absent or unsupported, opening MUST fail rather
than choosing the first discovered adapter. The route configuration format,
module distribution/package installation, and coexistence or replacement
rules for upstream `smbus2`/`spidev` remain to be designed. The no-source-
change goal applies only when deployment installs the OpenHIDBus shims in
the expected import environment, configures selectors, and uses operations
in the tested support matrix.

## I²C API

All handles on a channel share one session, lock and verified clock
cache, as [channel preparation](../reference/openhidbus-host.md#preparing-a-channel)
requires. Write the requested frequency in Hz exactly; a frequency above
1 MHz fails locally. Write the clock only when the cached
value differs. Reject
empty reads, writes and empty phases of combined APIs locally rather than
turning them into probes or different transactions. Only an explicit probe
API, such as `write_quick`, may submit two zero lengths, and only when
feature bit 2 is advertised. An ADDRESS_NACK from a probe means no target
acknowledged the address; it is a normal result, not a channel fault.

### Python: `smbus2`

Module and names: `smbus2.SMBus`, `smbus2.i2c_msg`.
The intended common call signatures and results are:

```python
SMBus(bus=None, force=False)
SMBus.open(bus)
SMBus.close()
SMBus.write_quick(i2c_addr, force=None) -> None
SMBus.read_quick(i2c_addr, force=None) -> None
SMBus.read_block_data(i2c_addr, register, force=None) -> list[int]
SMBus.read_byte(i2c_addr, force=None) -> int
SMBus.write_byte(i2c_addr, value, force=None) -> None
SMBus.read_byte_data(i2c_addr, register, force=None) -> int
SMBus.write_byte_data(i2c_addr, register, value, force=None) -> None
SMBus.read_word_data(i2c_addr, register, force=None) -> int
SMBus.write_word_data(i2c_addr, register, value, force=None) -> None
SMBus.read_i2c_block_data(i2c_addr, register, length, force=None) -> list[int]
SMBus.write_i2c_block_data(i2c_addr, register, data, force=None) -> None
SMBus.i2c_rdwr(*i2c_msgs) -> None
i2c_msg.read(address, length)
i2c_msg.write(address, buf)
```

`SMBus` MUST retain context-manager support and normal close behaviour.
`i2c_msg.read` exposes received bytes through the message object as in the
target API. The facade preserves seven-bit addresses and SMBus word
little-endian conventions. `force=None` and `force=False` are accepted for
call compatibility; `force=True` has no OHBP equivalent and MUST fail
explicitly.

| API operation | OHBP behaviour and support |
| --- | --- |
| `write_quick` | One [address probe](../reference/openhidbus-protocol.md) (`w=0`, `r=0`); only when feature bit 2 is advertised, otherwise unsupported without bus access |
| `read_byte`, `write_byte` | One raw one-byte read or write |
| `read_byte_data`, `write_byte_data` | Register byte followed by read, or register plus value write |
| `read_word_data`, `write_word_data` | Register plus two data bytes; SMBus word byte order |
| `read_i2c_block_data`, `write_i2c_block_data` | Register plus fixed-size block; bounded by OHBP capabilities and the target API's length rules |
| `i2c_rdwr` with one write message | One `I2C_TRANSFER` with `r=0` |
| `i2c_rdwr` with one read message | One `I2C_TRANSFER` with `w=0` |
| `i2c_rdwr` with one write then one read to the same address | One atomic `I2C_TRANSFER` with both counts positive and repeated START |
| Other message sequences | Explicit unsupported-operation error; arbitrary multi-message support is out of scope |
| `read_quick` | Explicit read-direction probe (`write_count=0xffff`, `read_count=0`); feature bit 4 required |
| `read_block_data` | One command-byte write followed by a count-prefixed read (`read_count=0xffff`); feature bits 1 and 3 required |

The [v1 transfer specification](../reference/openhidbus-protocol.md#i²c-transfer)
defines optional count-prefixed reads and read-direction probes. A future
facade implementing them can
map `read_block_data` to a one-byte command write followed by a count-prefixed
read, and `read_quick` to the explicit read-direction probe. It checks the
corresponding capabilities and wire version first. The SMBus API retains its
1-32-byte block limit and removes the wire Count from successful results;
the general protocol allows larger count-prefixed blocks. A Count above 32
can be a valid protocol result but must produce an explicit SMBus API error,
preserving the received result. Neither operation is implemented by the
current Python project. Arbitrary message sequences remain out of scope.

The current Python implementation still does not implement `read_quick` or
variable-length SMBus block reads. SMBus PEC, process calls, block process
calls, block writes and host-notify semantics are also unsupported by that
implementation. Their method names MAY be present for API shape,
but calls MUST raise a documented unsupported-operation exception without
touching the bus. A variable-length SMBus block read MUST NOT be emulated
as an arbitrary fixed-length raw I²C read. These restrictions describe the
initial implementation, not the optional v1 encodings above.

Example application code, unchanged between the upstream imports and the
OpenHIDBus compatibility modules:

```python
from smbus2 import SMBus, i2c_msg

with SMBus(1) as bus:
    bus.write_byte_data(0x50, 0x10, 0xAB)
    value = bus.read_byte_data(0x50, 0x10)
    write = i2c_msg.write(0x50, [0x10])
    read = i2c_msg.read(0x50, 2)
    bus.i2c_rdwr(write, read)
    result = list(read)
```

### C# / .NET: `System.Device.I2c`

The `I2cDevice` API below is defined by the .NET IoT
[`System.Device.Gpio` package](https://www.nuget.org/packages/System.Device.Gpio)
and documented in the [`I2cDevice` API reference](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice).
OpenHIDBus plans to implement an adapter for that API. The factory
`OpenHidBusI2c.Open(...)` is a proposed OpenHIDBus API, not an existing
`System.Device` method. Preserve the standard synchronous call surface:

```csharp
I2cDevice OpenHidBusI2c.Open(I2cConnectionSettings settings);

void I2cDevice.Read(Span<byte> buffer);
byte I2cDevice.ReadByte();
void I2cDevice.Write(ReadOnlySpan<byte> buffer);
void I2cDevice.WriteByte(byte value);
void I2cDevice.WriteRead(ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer);
void I2cDevice.Dispose();
```

Use the settings' logical bus selector to select the I²C channel, then
validate the target address against the advertised address modes and
apply the requested frequency exactly as an I²C clock write. `WriteRead` MUST map
to one atomic OHBP combined transfer. Unsupported selector, address mode,
speed or buffer length MUST raise a documented exception before bus access.
The package may provide async OHBP-specific methods as an extension; the
standard `I2cDevice` surface remains synchronous.

### Rust: OpenHIDBus-native API

Rust has no standard-library I²C/SPI device API. The primary Rust host API
will therefore be an idiomatic OpenHIDBus API, not a copy of the Python or
.NET surface. It uses typed configuration, mutable device handles for
serialized operations, and `Result` with explicit errors. These names and
signatures are a project proposal, not an existing Rust ecosystem standard.

```rust
pub struct I2cSettings {
    pub address: I2cAddress,
    pub speed_hz: u32,
}

pub enum I2cAddress {
    SevenBit(u8),
    TenBit(u16),
}
```

Proposed method signatures (API sketch):

```text
Adapter::discover() -> Result<Vec<DeviceInfo>, Error>
Adapter::open(device: DeviceInfo) -> Result<Adapter, Error>
Adapter::i2c(settings: I2cSettings) -> Result<I2cDevice, Error>
I2cDevice::write(&mut self, data: &[u8]) -> Result<(), Error>
I2cDevice::read(&mut self, data: &mut [u8]) -> Result<(), Error>
I2cDevice::write_read(&mut self, write: &[u8], read: &mut [u8])
    -> Result<(), Error>
```

The application selects a `DeviceInfo` from discovery through its own
configuration or user choice; the library MUST NOT silently choose an
arbitrary interface. A `DeviceInfo` identifies one channel of an adapter;
multiple entries may share one adapter identifier and one HID interface.
Independent channels may run bus operations concurrently. `speed_hz` is
written exactly as the I²C clock; a
stalled write or mismatched read-back is an error, never rounded.
Address variants validate against the advertised address modes. `write_read`
maps to one atomic OHBP combined transfer. Errors MUST distinguish local
invalid configuration, unsupported capability, device-reported bus status,
transport failure and unknown completion. No `no_std` device I/O is implied:
the `no_std` crate owns the protocol codec; this host API requires `std`.

## SPI API

### Python: `spidev`

Module and name: `spidev.SpiDev`. The intended common surface is:

```python
SpiDev()
SpiDev.open(bus, device)
SpiDev.open_path(path)
SpiDev.close()
SpiDev.xfer(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.xfer2(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.xfer3(values, speed_hz=0, delay_usec=0, bits_per_word=0) -> list[int]
SpiDev.readbytes(n) -> list[int]
SpiDev.writebytes(values) -> None
SpiDev.writebytes2(values) -> None
```

Supported settings are `mode`, `max_speed_hz`, `bits_per_word`, `lsbfirst`
and `cshigh`. The OHBP mapping supports modes 0-3 when advertised,
eight-bit words, and advertised bit order and fixed chip-select polarity.
`cshigh` must match the selected line's advertised polarity; it cannot
reconfigure the line. `max_speed_hz` maps to the channel's
[clock ceiling](../reference/openhidbus-protocol.md): the
facade writes `max_speed_hz` as `clock_hz`, so the clock never exceeds
the request, and exposes the committed `clock_hz`. A value above
`2^32 - 1` is written as `2^32 - 1`. Zero, or a stalled write, MUST raise
an error; the facade
MUST NOT pick a faster rate. A nonzero per-transfer `speed_hz` is handled
the same way before that exchange. `bits_per_word` other
than 8 and settings such as `no_cs`, `threewire`, `loop`, `read0` and
`mosi_idle_low` MUST fail explicitly.

For a transfer within the adapter's advertised maximum:

* `xfer` and `xfer2` map to one `SPI_EXCHANGE`; they return one received
  integer per transmitted integer. The entire exchange uses one chip-select
  interval. Their platform-specific multi-chunk behaviours are not emulated.
* `xfer3`, `writebytes2` and any other arbitrary-length helper MUST reject
  data exceeding the advertised maximum. They MUST NOT split a logical
  transaction into multiple selects.
* `readbytes(n)` maps to a read-only exchange with fill byte `00`.
  `writebytes(values)` maps to a write-only exchange.
* Nonzero `delay_usec` is unsupported in OHBP 0.1. It MUST fail before
  transfer.

Example:

```python
import spidev

spi = spidev.SpiDev()
spi.open(0, 0)
spi.mode = 0
spi.max_speed_hz = 1_000_000
received = spi.xfer2([0x9F, 0x00])
spi.close()
```

### C# / .NET: `System.Device.Spi`

The `SpiDevice` API below is defined by the .NET IoT
[`System.Device.Gpio` package](https://www.nuget.org/packages/System.Device.Gpio)
and documented in the [`SpiDevice` API reference](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice).
OpenHIDBus plans to implement an adapter for that API. The factory
`OpenHidBusSpi.Open(...)` is a proposed OpenHIDBus API, not an existing
`System.Device` method:

```csharp
SpiDevice OpenHidBusSpi.Open(SpiConnectionSettings settings);

void SpiDevice.Read(Span<byte> buffer);
byte SpiDevice.ReadByte();
void SpiDevice.Write(ReadOnlySpan<byte> data);
void SpiDevice.WriteByte(byte value);
void SpiDevice.TransferFullDuplex(
    ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer);
void SpiDevice.Dispose();
```

Map bus selector, chip-select line, mode, eight-bit data width and frequency
to the configured SPI channel and its advertised capabilities.
Each call MUST preserve one select interval for the complete transfer.
`Read` maps to a read-only exchange with fill byte `00`, `Write` to a
write-only exchange and `TransferFullDuplex` to a full-duplex one.
Reject unequal read/write buffer lengths, unsupported widths and transfers over the adapter limit before bus
activity. `ClockFrequency` is written as the channel's clock ceiling in
Hz; a rejected ceiling fails before bus activity, and
the produced rate is exposed through the OpenHIDBus-specific interface.

Async APIs, discovery details and richer OHBP status/progress belong in
additional OpenHIDBus-specific interfaces, not incompatible changes to
`System.Device` methods. Cancellation after submission does not imply
rollback; detailed APIs MUST expose uncertain completion.

### Rust: OpenHIDBus-native API

The Rust SPI surface uses typed settings and explicit buffers for each
[direction](../reference/openhidbus-protocol.md).
It is a project API, not an attempt to mirror `spidev` or the .NET method
names:

```rust
pub struct SpiSettings {
    pub chip_select: u8,
    pub speed_hz: u32,
    pub mode: SpiMode,
    pub bit_order: BitOrder,
    pub chip_select_active_high: bool,
}
```

Proposed method signatures (API sketch):

```text
Adapter::spi(settings: SpiSettings) -> Result<SpiDevice, Error>
SpiDevice::transfer(&mut self, write: &[u8], read: &mut [u8])
    -> Result<(), Error>
SpiDevice::transfer_in_place(&mut self, data: &mut [u8])
    -> Result<(), Error>
SpiDevice::write(&mut self, data: &[u8]) -> Result<(), Error>
SpiDevice::read(&mut self, fill: u8, read: &mut [u8])
    -> Result<(), Error>
```

`transfer` requires equal buffer lengths and maps to one `SPI_EXCHANGE`;
`transfer_in_place` exchanges each byte in the same buffer. `write` and
`read` map to write-only and read-only exchanges. Each keeps one
select interval for that call. `speed_hz` is a ceiling written in Hz,
and the committed `clock_hz` is returned in device information. Modes, bit orders, polarity, and
transfer lengths MUST be validated against discovered capabilities before
submission. Unsupported delay or multi-operation sequences return an
explicit error rather than being split or approximated.

The Rust crate MAY later provide optional adapters for `embedded-hal` 1.0
traits. Such adapters are not the primary API and MUST reject trait
operations whose transaction boundaries or delays cannot be represented
by OHBP 0.1. For `I2c::transaction`, where adjacent
operations of the same kind have no repeated START between them, map:

| Operations | OHBP request |
| --- | --- |
| One or more writes | One write; data concatenated, within `max_write` |
| One or more reads | One read; lengths summed, within `max_read` |
| Writes, then reads | One write-read, if feature bit 1 is advertised |
| Empty, a read followed by a write, or anything else | Unsupported-operation error without bus access |

`i2c_rdwr` messages are separated by repeated STARTs, so they are never
merged; only the sequences listed for `smbus2` are supported.

## Upstream API references

* [`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html)
* [`smbus2` operations](https://smbus2.readthedocs.io/en/latest/operations.html)
* [py-spidev API documentation](https://github.com/doceme/py-spidev/blob/master/README.md)
* [`.NET I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice)
* [`.NET SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice)
* [Rust API Guidelines](https://rust-lang.github.io/api-guidelines/)
* [`embedded-hal` 1.0 API](https://docs.rs/embedded-hal/latest/embedded_hal/) (optional adapter target, not the native API)
