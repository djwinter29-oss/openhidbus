# Language API profiles

## Language API mapping

Each profile describes a host library's API relative to the upstream library
it resembles. The Python profile describes the implemented `SMBus` and
`SpiDev` facades. Bounded .NET I²C and SPI subsets are implemented; the Rust
profile remains a proposal until its host documentation states otherwise.
A profile is not a claim of drop-in
compatibility. The protocol and host references govern any conflict, including
recovery and wire behavior. MUST in these profiles describes the library
contract, not an additional wire requirement.

Each profile distinguishes the **upstream-compatible subset**,
**OpenHIDBus extensions** and **limits or differences**. Compatibility is a
test target, not a claim that every upstream API or behavior is supported.
Session, history, board-safety and detailed result handling are
OpenHIDBus-specific facilities, not additions to the upstream libraries.

### Python compatibility goal

The facades follow the `smbus2` and `spidev` APIs under the `openhidbus`
import name, so they coexist with the upstream packages; porting an
application starts with changing its import. The test
targets are `smbus2` 0.6.1 and `spidev` 3.8, not evidence of compatibility.
Unsupported calls fail explicitly without bus activity, with an `OSError`
whose `errno` is `EOPNOTSUPP`. Bus and transport failures are `OSError`
subclasses with Linux I²C fault codes in `errno`, as upstream callers expect.

Bus numbers are channel numbers of an adapter, not Linux device nodes. With
one connected adapter, `SMBus(bus)` and `SpiDev(bus, client)` use it; with
several, an `adapter=` selector chooses one, and an ambiguous choice fails
before Output. Facades that open the same adapter share one session. Like
the Linux tools, the facades do not track history: they use the channel's
current I²C rate and, unless the caller supplies the board
wiring, the current SPI chip-select polarity, and they assume no external
selects. The user ensures exclusive access and safe settings.

### I²C API

All bindings follow the shared [I²C channel](../docs/design/host-architecture.md#i2c-channel) clock and
serialization rules.

Native APIs preserve the explicit seven-bit or ten-bit address tag. A
compatibility facade must preserve the upstream API's address mode when it
expresses one; a seven-bit-only surface must reject out-of-range values
rather than infer ten-bit addressing. Read-direction probes are seven-bit
only on every surface.

Reject empty reads, writes and empty phases of combined APIs locally rather than
turning them into probes or different transactions. Only an explicit probe
API, such as `write_quick`, may submit two zero lengths, and only when
feature bit 2 is advertised. An ADDRESS_NACK from a probe means no target
acknowledged the address; it is a normal result, not a channel fault.

#### Python: `smbus2`

**Upstream-compatible subset:** The `SMBus` and `i2c_msg` facade follows
the
[`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html)
(latest documentation, not necessarily the pinned version). It covers byte,
word and fixed-length block reads/writes, capability-gated `write_quick` and
`read_block_data`, and `i2c_rdwr` with one read, one write, or one write
followed by one read to the same address. Word data is little-endian.

**OpenHIDBus extensions:** `read_quick` performs a read-direction probe.
`SMBusBlockLengthError` carries Count and returned data when a count-prefixed
block exceeds 32 bytes. Neither is an upstream `smbus2` API.

**Limits and differences:** Count-prefixed block reads remove Count on success.
`force` is accepted and ignored. As upstream does without adapter PEC support,
`pec` reads 0 and enabling PEC fails. `i2c_msg` has no ctypes `buf` pointer.
Arbitrary message lists and unsupported SMBus operations fail rather than
changing transaction semantics. A missing adapter, channel or chip select
raises `FileNotFoundError` (`ENOENT`), as for a missing device node. `fd` is
always `None`. Routing and board/session
configuration are OpenHIDBus-specific.

#### C# / .NET: `System.Device.I2c`

**Upstream-compatible subset:** The experimental binding returns a
[`System.Device.I2c.I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice).
`WriteRead` maps to one combined transaction, and the standard API remains
synchronous.

**OpenHIDBus extensions:** `OpenHidBusI2c.Open(session, settings, frequencyHz)`
is a project factory, not a `System.Device` method. It uses a caller-owned,
bus-enabled session and supplies the rate absent from `I2cConnectionSettings`.
`OpenHidBusI2cException.Result` preserves known failure and partial-progress
details. The native API exposes asynchronous operations separately.

**Limits and differences:** `BusId` is the channel on the supplied session,
not a Linux bus number. Only non-reserved seven-bit addresses and nonempty
phases are supported. Adapter routing, capabilities and transaction limits
are OpenHIDBus-specific; unsupported operations fail explicitly. See the
[.NET status](dotnet/implementation-status.md) for verification limits.

#### Rust: OpenHIDBus-native API

**OpenHIDBus-native API:** The proposed API selects an adapter and channel
explicitly and exposes typed address/rate settings plus `read`, `write` and
`write_read`. The names resemble
[`embedded-hal` I²C methods](https://docs.rs/embedded-hal/1.0.0/embedded_hal/i2c/trait.I2c.html),
but the native API is not the trait. `write_read` is one combined transaction.
Handles use `Result` to distinguish validation, peer and transport errors.
Host I/O requires `std`; the protocol codec may use `no_std`.

**Optional upstream adapter:** A proposed
[`embedded-hal` 1.0 I²C adapter](https://docs.rs/embedded-hal/1.0.0/embedded_hal/i2c/trait.I2c.html)
preserves the trait's transaction boundaries for a bounded subset. Adjacent
operations of the same kind may be combined into a read, write or
capability-gated write-read; read-then-write, other unsupported sequences and
empty buffers fail without bus access.

### SPI API

#### Python: `spidev`

**Upstream-compatible subset:** The `SpiDev` facade follows the
[`spidev` 3.8 API](https://github.com/doceme/py-spidev/blob/v3.8/README.md).
It supports advertised modes and bit order, eight-bit words and trusted
chip-select polarity. `max_speed_hz` is a ceiling; a nonzero per-transfer
speed overrides it for that call only. As upstream, `xfer` and `xfer2` write
the received bytes into a list argument and return it, return a new tuple for a
tuple argument and a new list otherwise; `xfer3` always returns a new tuple.
`xfer`, `xfer2`, `xfer3`, `readbytes` and `writebytes` each use one exchange.

**OpenHIDBus extensions:** The `adapter=` and `cs_polarity_mask=` keywords
select the adapter and supply board wiring; explicit channels and external-select
coordination use the native channel API.

**Limits and differences:** `xfer` keeps chip select asserted for the whole
exchange, whereas upstream `spidev` releases it between blocks. Explicitly
requested nonzero delays and oversized transfers are rejected instead of
split. The facade preserves existing channel settings, including delays, and
rejects an unsafe polarity or unsupported selection rather than reconfiguring
them. `no_cs`, `threewire`, `loop`, `read0` and `mosi_idle_low` read `False`;
enabling one fails. `fileno()` fails because there is no OS file descriptor,
and `readbytes` rejects a nonpositive length instead of reading one byte.

#### C# / .NET: `System.Device.Spi`

**Upstream-compatible subset:** The experimental binding returns a
[`System.Device.Spi.SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice).
The test target is `System.Device.Gpio` 3.0.0, which the .NET core also uses
for its I²C adapter; this is not a compatibility claim. Each read, write or
full-duplex transfer uses one select interval.

**OpenHIDBus extensions:** `OpenHidBusSpi.Open(session, settings, safety)` is
a project factory, not a `System.Device` method. The `safety` object carries
the trusted board-wide polarity mask and no-external-selects assertion. The
caller or backend supplies the trusted board-wide mask and board-specific
physical-safety evidence; neither is inferred from one select or from INFO.
Missing or invalid assurance prevents configuration changes and exchanges.
The same safety object must be retained across participating adapters and
sessions; it is not cross-process coordination. `ActualClockFrequencyHz`
reports the most recently confirmed rate, or null with unverified history.
`OpenHidBusSpiException.Result` preserves known operation and INFO outcomes.
See the [.NET README](dotnet/README.md) for recovery requirements.
Native external-select coordination is a separate OpenHIDBus channel API;
it does not extend the `System.Device.Spi` subset.

Snapshot the supplied `SpiConnectionSettings` when opening; later mutations do
not change the device, and `ConnectionSettings` returns a copy. Resolve `BusId`
through an unambiguous configured adapter/channel route, not an assumed Linux
bus number. Map `ChipSelectLine` to an advertised select and require its
`ChipSelectLineActiveState` to match the trusted board-wide mask. Map `Mode`
and `DataFlow` to the exchange mode and bit order, and require `DataBitLength`
to be eight. Reject an unknown route, invalid enum, unsupported mode or bit
order, conflicting polarity, or unavailable select, including an unspecified
select, before configuration changes or exchange.

For this profile, treat the positive `ClockFrequency` as a maximum
nominal rate for every exchange. Under the channel gate, prepare it and check
INFO as described in the [SPI channel](../docs/design/host-architecture.md#spi-channel); another handle's clock
change does not reserve or replace this device's requested ceiling. The
adapter may select a lower supported rate. This quantization is a documented
profile limitation, not a claim that the requested and actual rates are equal.
Expose the confirmed rate through an OpenHIDBus-specific result or diagnostic;
`ConnectionSettings` retains the requested value. Reject an invalid or
below-minimum ceiling before Output. Preserve the clock result and any failed
INFO check if preparation fails, and send no exchange. A read uses a zero
`fill` byte; a write discards received samples.

**Limits and differences:** Unsupported widths, unequal full-duplex buffers
and over-limit transfers fail. This profile requires automatic select,
four-wire mode and zero configured delays. Check the current validated settings
under the channel gate before each exchange, treating INFO's `0xff` word delay
as unsupported rather than a configured delay. If the settings do not meet the
profile, reject the operation rather than silently changing them. A caller may
explicitly request a safe configuration through the native API before using the
profile.

#### Rust: OpenHIDBus-native API

**OpenHIDBus-native API:** The proposed API uses typed SPI settings, a trusted
channel-wide polarity mask and explicit read/write buffers. `transfer`,
`transfer_in_place`, `read` and `write` each preserve one select interval;
full-duplex buffers must match. These names resemble
[`embedded-hal` SPI methods](https://docs.rs/embedded-hal/1.0.0/embedded_hal/spi/trait.SpiDevice.html)
but do not make the native API an `embedded-hal` implementation.

**Optional upstream adapter:** A proposed
[`SpiDevice` adapter](https://docs.rs/embedded-hal/1.0.0/embedded_hal/spi/trait.SpiDevice.html)
is deferred until its failure-time behavior can be reconciled with and
validated against the trait contract; the native SPI API remains the target.

**Limits and differences:** A future SPI adapter's candidate subset is exactly
one nonempty `Read`, `Write`,
`Transfer` or `TransferInPlace` operation; `Transfer` requires equal buffer
lengths. `DelayNs`, multiple operations, empty operations and empty
transactions would be rejected before Output or select assertion, rather than
split or approximated. This is narrower than the trait's general transaction
and unequal-length transfer semantics.

A timeout or `INTERNAL` result can leave an SPI exchange physically active
after the host reports an error. Do not claim that select is inactive or that
the transaction has finished. Preserve the original outcome and any cleanup
failure, block affected exchanges and configuration changes until safety is
established, and follow the [external-select safety procedure](../docs/reference/openhidbus-host.md#spi-configuration).
Do not force deselection or retry automatically. Before implementing or
claiming a `SpiDevice` adapter, verify whether its required transaction and cleanup
semantics can be met under those failure conditions without violating that
procedure. No such compatibility has been established.

### Upstream API references

* [`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html) (latest documentation)
* [py-spidev 3.8 API documentation](https://github.com/doceme/py-spidev/blob/v3.8/README.md)
* [`.NET I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice)
* [`.NET SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice) and [`System.Device.Gpio` 3.0.0](https://www.nuget.org/packages/System.Device.Gpio/3.0.0)
* [`embedded-hal` 1.0 API](https://docs.rs/embedded-hal/1.0.0/embedded_hal/) (optional adapter target, not the native API)
