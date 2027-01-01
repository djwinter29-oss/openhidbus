# OpenHIDBus for Python

`openhidbus` is the Python host for [OpenHIDBus](https://github.com/djwinter29-oss/openhidbus/tree/main/),
a vendor-neutral USB HID protocol for I²C and SPI master adapters. It provides:

* `get_adapter()` and one `Adapter` for device and bus operations;
* `SMBus` and `SpiDev` classes with APIs similar to `smbus2` and `spidev`;
* the `ohbp` command-line tool, with `i2c-tools`-style I²C commands, a
  `spidev_test`-style SPI command and adapter discovery, information and
  reset commands;
* type information (`py.typed`).

Programs import `SMBus` and `SpiDev` from `openhidbus`, so the package can be
installed alongside `smbus2` and `spidev`. It is not a drop-in replacement:
unsupported calls fail explicitly instead of being emulated.

The bundled HIDAPI backend currently supports read-only discovery and
information, but not channel Output. It cannot prove Input/Output initiation
ordering or establish a clean traffic boundary with valid channel sequence
history, so `bus_io=True`, the I²C/SPI facades and CLI bus commands fail closed.
Explicit reset remains caller-directed.

The `ohbp` public entry point exports `Adapter`, acquisition helpers
(`get_adapter`, `open_adapter`, `discover_adapters`) and supported protocol models.
The adapter owns decoded information and device/I²C/SPI operations; raw reports
and channel engines are private. The CLI, wrappers and root package exports use
this public entry point, not OHBP implementation modules or private engines.
Backend/framing plumbing and white-box tests may use internal wire helpers.
OHBP also owns acquisition, backend binding
and single-write authorized reset in private modules; there is no separate
`adapter` package or forwarding shim. The `i2c` and `spi` packages
translate SMBus/SpiDev calls into handle operations, without parsing reports.
One private OHBP transport owns shared HID I/O. There is no adapter runtime package,
separate request tracker or second channel map. Bounded native waits, response
correlation and explicit recovery safeguards remain necessary. None of these
APIs bypasses the bundled backend's Output refusal.

Internally, `_adapter.py` contains only adapter Feature decoding and reset
models. Wire coding has two private layers:
[`_frame.py`](src/openhidbus/ohbp/_frame.py) fragments and reassembles HID reports;
[`_stream.py`](src/openhidbus/ohbp/_stream.py) encodes message headers and
I²C/SPI commands and validates their responses. INFO models remain separate.
Transactions have one typed path: validate, read fresh INFO under the channel
gate, send once and decode the matching response. The redundant raw-stream
execution path is removed. Injected-channel interfaces contain only the
methods needed by SMBus/SpiDev, not a second native control API.
Raw Feature reads are internal; application callers use the decoded
`get_device_info`, `get_i2c_info`, `get_spi_info` and `status` APIs.
The top-level `backend.py`, `_channels.py` and `_hid_io.py` modules are removed
without aliases. Required connection, native-wait and transaction machinery
resides together in private
[`ohbp/_transport.py`](src/openhidbus/ohbp/_transport.py); application imports
are unchanged.

See the [implementation status](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/implementation-status.md)
for implementation and verification gaps.

## Channel stream API

`Adapter.send(channel, cmd, write=b"", read_length=0, *, target=0)` returns
immutable `bytes` on success, including `b""` for a write-only operation.
For example, one I²C write/read with repeated START is expressed as:

```python
data = adapter.send(0, 0x20, b"\x10", 4, target=0x50)
```

This illustrates the API, not available hardware execution: the bundled HIDAPI
transport still refuses channel Output. `send` uses the existing typed
transaction path and never bypasses that refusal.

- `cmd` is `0x20` for I²C transfer or `0x40` for SPI exchange; the channel is
  zero-based within that bus family.
- `target` uses the protocol's I²C address or SPI select/mode/duplex fields.
  Sequence numbers are allocated internally, not supplied by callers.
- I²C `read_length=0xffff` requests a count-prefixed read, retaining its Count
  byte. Empty I²C counts request a write-direction probe; `read_probe=True`
  explicitly requests the read-direction form, which can leave the bus stuck.
- Optional `clock_hz` checks the current clock (exact I²C rate, SPI ceiling);
  `fill` and `settings` apply only to SPI. They do not configure the device.
  SPI still requires its explicit board/select binding through `spi_setup`.
- A valid non-success peer status raises `DeviceError`, retaining `status`,
  `write_count` and partial `read_data`. Timeouts, disconnection or malformed
  responses raise transport exceptions; no operation is automatically retried.

Clock/configuration/reset methods remain explicit. Existing receipt-aware
conveniences remain on the same transaction path: SpiDev needs the clock
captured during its exchange, not a potentially changed INFO read afterward.
SMBus uses `send` for adapter-backed transfers and probes. Result/INFO/settings
models remain public, but wire-command classes and the former `codec`,
`i2c_commands` and `spi_commands` modules are removed without aliases.

## Requirements

* Python 3.10 or later on Linux, Windows or macOS.
* The [`hidapi`](https://pypi.org/project/hidapi/) binding, version 0.15 or
  later, installed automatically.
* An adapter running OpenHIDBus firmware for the current
  [protocol](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md).
  The [reference firmware](https://github.com/djwinter29-oss/openhidbus/tree/main/firmware)
  runs on RP2040 and RP2350 boards.

## Installation

```sh
python3 -m pip install openhidbus
```

The installed version is `openhidbus.__version__` and `ohbp --version`.

On Linux, the user needs read/write access to the adapter's `/dev/hidraw*`
node. The project ships no udev rule; grant narrow access to the adapter
rather than making device nodes world-writable.

## Quick start

List adapters and show their identity and channels. These commands only read
from the adapter:

```sh
ohbp device list
ohbp device info
```

Acquire a handle and read decoded information:

```python
from openhidbus.ohbp import get_adapter

adapter = get_adapter()
if adapter is None:
    print("No matching adapter.")
else:
    with adapter:
        device = adapter.get_device_info()
        if device.i2c_count:
            info = adapter.get_i2c_info(0)
            print(info.clock_hz, info.statistics.transactions)
```

`get_adapter()` opens the first candidate in enumeration order on first use.
`get_adapter(selector)` matches an exact selector from `ohbp device list`.
`None` means only that no candidate matches. Permission, opening, validation
and timeout failures raise; a failed candidate is never skipped. Enumeration
order is not stable, so use a selector when choosing the device matters.
The CLI keeps its explicit-choice rule when several adapters are present.

The factory reuses one live `Adapter` per hardware selector in this process.
Repeated default calls reuse the first adapter selected by the default factory.
`open_adapter` uses the same registry, while retaining its single-candidate
default. Closing an adapter closes it for all shared callers; the next
acquisition opens a new object. Reuse does not re-enumerate or prove that the
device is still connected. Close a failed or reset-fenced adapter explicitly
before reacquiring. Other processes are not coordinated.
An existing adapter's bus-I/O mode and wait allowance are not silently changed;
conflicting explicit acquisition settings require closing it first.

The adapter derives channel report IDs from validated Device Identity.
`identity` belongs directly to the adapter; `get_device_info()` refreshes its
decoded metadata without adopting a changed session or channel layout.
`name` uses the reported board name, MCU name, or hardware selector as fallback.
A changed session/layout fences the old adapter and requires rediscovery.
Opening an adapter reads identity and reset status, not channel INFO.
`get_i2c_info(channel)` and `get_spi_info(channel)` read that channel
on demand and return named `statistics` (`controls`, `faults`, `transactions`,
`tx_bytes`, `rx_bytes`, `discards`), settings and capabilities. They do not
return adapter-cached snapshots. OHBP uses operation-local INFO and retains
only immutable channel bindings and transport safety history.
Normal Feature reads on an active channel also run its OHBP-owned validation;
invalid INFO raises explicitly and fences further channel work.
The adapter-wide `refresh()` scan and aggregate channel-status fields are removed.
The CLI's `device info` command explicitly reads channels when requested.

The `i2c` package exports `SMBus`, `I2cMessage` and `i2c_msg`; `spi` exports
`SpiDev` and `verify_spidev_settings`. Protocol models and native channel
implementation modules live under `ohbp`, not the wrapper packages. The
top-level `openhidbus` API continues to expose its supported model types.

Wrappers borrow adapters from the factory or an explicitly supplied `adapter=`.
Closing or collecting a wrapper does not close shared hardware. Close the
adapter explicitly, or use it as a context manager around the wrappers.
Explicitly supplied standalone channel objects are still owned by their wrapper.
There is no reference-counting or last-wrapper-close policy.

### Handle operations

| Operation | Result |
| --- | --- |
| `get_device_info()` | Decoded Device Identity |
| `get_i2c_info(channel)`, `get_spi_info(channel)` | Fresh validated INFO with named statistics |
| `i2c_read(channel, address, length)` | Read bytes |
| `i2c_write(channel, address, data)` | Peer-confirmed write count |
| `i2c_write_read(channel, address, data, length)` | Read bytes from one combined transaction |
| `i2c_transfer(channel, address, data, length)` | Full result with counts and data |
| `i2c_setup(channel)` | Bind validated channel limits; no configuration or transfer |
| `i2c_set_clock(channel, rate_hz)` | Explicit exact-clock command and verified INFO |
| `spi_setup(channel, expected_cs_high, ...)` | Bind board/select safety; no transfer |
| `spi_read(channel, chip_select, length)` | Read bytes |
| `spi_write(channel, chip_select, data)` | No return value after confirmed success |
| `spi_transfer(channel, chip_select, data, length, ...)` | Received bytes and committed clock in `SpiExchangeResult` |
| `spi_set_clock(channel, ceiling_hz)` | Explicit clock-ceiling command and verified INFO |
| `spi_set_config(channel, settings)` | Explicit complete configuration and verified INFO |
| `device_reset(authorization)` | Reset acceptance or uncertainty, not reboot confirmation |
| `i2c_invalidate(channel)`, `spi_invalidate(channel)` | Fence uncertain work; no reset or replay |
| `close()` / context manager | Retire the opened interface |

I²C operations read fresh INFO under the channel gate and require Ready.
A per-call `rate_hz` is an expected exact current rate, not a configuration
request; a mismatch is rejected before Output. Without it, the current
validated clock is used. Configure with `i2c_set_clock` explicitly before
transfers. Counted transfers, explicit probes and authorized resets are also
on the handle. Uncertain control outcomes and pending post-command checks
continue to block unsafe reuse.

Before SPI operations, call `spi_setup()` with the trusted board-wide polarity
mask and either `no_external_selects=True` or an `external_select_coordinator`.
The binding cannot be replaced; later setup without a new coordinator retains
the existing one. Transfers read fresh INFO and require Ready. They accept
mode and bit order as wire arguments. A speed is a ceiling check on the current
clock; it does not select a new rate. Use `spi_set_clock` explicitly to select
the highest realizable rate under a ceiling. Optional per-call `settings`
must match current INFO; use `spi_set_config` to change them.
`spi_transfer(..., half_duplex=True)` is write-then-read in one select interval;
the default is full duplex. Settings and clock setters do not reserve a later
transfer. `get_spi_cleanup(channel)` exposes outstanding select cleanup,
including after close.

Reset evidence is `SystemResetAuthorization` from `openhidbus.ohbp`.
Uncertain acceptance must not be retried or passed to restart confirmation.
Import result, settings and address models from the same public entry point.
Their implementation modules and the native channel engines remain internal.

`SMBus(0, adapter=adapter)` and `SpiDev(0, 0, adapter=adapter)` reuse the
adapter through public operations and read capabilities from decoded INFO.
They do not obtain its private bindings. Closing either wrapper leaves the adapter usable,
whether it was supplied explicitly or acquired from the factory.

See the [development guide](DEVELOPMENT.md#how-it-works) for execution and recovery.

The I²C/SPI APIs and CLI frontends are present but currently refuse bus
operations. Do not use them against hardware until the bundled backend can
prove the required output-ordering and clean-boundary guarantees.

When more than one adapter is connected, select one with `--device PATH` in
the CLI or `adapter=` in Python.

## Safety

* The library cannot stop other software, including WebHID clients, from
  opening an adapter. Exclusive ownership is separate from host-queue proof.
* A new session, reset or replug alone does not prove that earlier Output
  cannot arrive, buffered Input cannot reach a new request, or channel sequence
  history is known. The bundled backend cannot establish that clean boundary,
  so it blocks channel Output rather than treating caller acceptance as proof.
* Accessing a peripheral can change its state, even for a read. Choose bus
  rates that are safe for every attached device.
* Address probes (`write_quick`, `read_quick`, `i2cdetect`) can upset some
  devices; a read-direction probe can leave a target holding SDA low and
  block the bus. Only probe buses whose devices tolerate it.
* For SPI, a wrong chip-select polarity mask can select the wrong peripheral.
  Check the polarity of every select on the channel, including unused ones.
* Operations are never split, retried or reset automatically. When a future
  backend reports unknown completion, check the peripheral before deciding
  what to do.
* `ohbp device reset` reboots the adapter and interrupts every channel. Use it
  only when no prior reset can still arrive and a board-wide reset is safe.

## I²C and SPI APIs

The handle, `SMBus` and `SpiDev` expose the bounded API profiles, but
the current backend does not admit their Output. `get_adapter()` still returns
a usable information handle; bus operations raise `UnsupportedOperationError`.
Acquisition enables channel I/O only if the backend proves both required
safety guarantees, without a caller flag overriding them. Compatibility
facades that open an adapter internally fail closed as well.

On an admitted backend, transactions use fresh INFO rather than cached
prepared state. They never configure or reset a channel implicitly.
Explicit clock/configuration setters send once and verify their command;
pending INFO checks must complete before another transfer. Ready alone does
not prove idle or a clean stream: shared transport correlation and uncertainty
fences still apply.

For a backend that admits Output, configure explicitly at application level:

```python
from openhidbus.i2c import SMBus

# adapter is an already-opened handle owned by this application.
adapter.i2c_set_clock(0, 100_000)
with SMBus(0, adapter=adapter, rate_hz=100_000) as bus:
    value = bus.read_byte_data(0x50, 0x10)
```

The setter does not reserve the clock. If another caller changes it before the
transfer, the expected-rate check rejects the transfer without reconfiguration.
The CLI performs its requested clock changes explicitly and carries those
expectations into transactions. `spidev_test` also explicitly selects its
four-wire, automatic-select, zero-delay profile. A later failure reports
earlier confirmed controls; it does not imply those changes were rolled back.

Discovery and opening share a 10-second budget. On `HidDiscoveryTimeout`,
the `completion` future observes late work and cleanup; it may remain pending
or raise a late failure. The timeout does not cancel native I/O. Avoid
reopening the same adapter while cleanup is pending. Exiting the process can
prevent cleanup from finishing.

Supported operations:

* quick, byte and byte-data reads and writes, word data, process call, block
  write, block process call and block read;
* fixed-length I²C block reads and writes (1–32 bytes);
* raw `read`, `write` and `write_read`;
* `i2c_rdwr` with `i2c_msg` (also exported as `I2cMessage`): one read, one
  write, or one write followed by a read at the same address. Register reads
  are single combined transfers.

Differences from `smbus2`:

* Addresses are seven-bit, in `0x08..0x77`.
* A request longer than the channel's advertised limits is rejected before
  anything is sent, with both lengths in the error. Requests that would need
  more than one HID Output report are also rejected; the library does not
  silently split them across a backend without an established ordering
  guarantee. Block-write limits include the command and count bytes.
* `read_block_data` and `block_process_call` need count-prefixed reads, and
  `write_quick` and `read_quick` need the matching probe support. If the
  adapter does not advertise it, the call raises `UnsupportedOperationError`.
  A block response longer than 32 bytes raises `SMBusBlockLengthError`, which
  keeps the Count and the data.
* `pec` reads `0`; enabling PEC raises `UnsupportedOperationError`. `force` is
  accepted and ignored.
* `funcs` is a conservative bitmask derived from the channel's capabilities.
  `fd` is `None`, and `i2c_msg` has no ctypes `buf` pointer.

## SPI with `SpiDev`

`SpiDev(bus, client)`, `open(bus, device)` and `open_path("/dev/spidevB.C")`
open SPI channel `bus` and use chip select `client`. As with Linux spidev, the
facade assumes no other device drives the channel's selects. It uses the
adapter's current chip-select polarity unless `cs_polarity_mask=` gives the
board wiring; `cshigh` starts from that polarity.

* `xfer`, `xfer2` and `xfer3` each perform one full-duplex exchange. As in
  `spidev`, `xfer` and `xfer2` update a list argument in place and return it,
  return a tuple for a tuple and a new list otherwise; `xfer3` returns a
  tuple. Unlike `spidev`, `xfer` keeps chip select asserted for the whole
  exchange; see the
  [compatibility profile](https://github.com/djwinter29-oss/openhidbus/blob/main/host/api-profiles.md#python-spidev).
* `readbytes(n)` reads `n` bytes (at least one) and sends `0x00`;
  `writebytes` and `writebytes2` only write.
* `max_speed_hz` is a requested ceiling; a nonzero per-transfer speed overrides
  that check for one exchange. Neither changes the channel clock; configure it
  through `spi_set_clock`. `max_speed_hz` retains the requested ceiling,
  while `committed_speed_hz` reports the last successful exchange's rate.
* `mode`, `lsbfirst` and `cshigh` are checked against the adapter's
  capabilities.

Differences from `spidev`:

* Only 8-bit words and zero delays are supported; nonzero delays already set
  on the channel are kept. If the channel is currently in three-wire mode,
  `xfer`, `xfer2` and `xfer3` raise `UnsupportedOperationError`.
* `no_cs`, `threewire`, `loop`, `read0` and `mosi_idle_low` read `False`;
  setting them to `True` raises `UnsupportedOperationError`.
* Requests above the channel's advertised limits, or those that need more than
  one HID Output report, are rejected, not split.
* `fileno()` raises `UnsupportedOperationError`; there is no OS file
  descriptor. There is no `spidev` import name. `SpiDev()` creates an unbound
  object for `open` or `open_path`.

## Errors

As with `smbus2` and `spidev`, bus and transport failures are `OSError`
subclasses, so `except OSError` handlers keep working. `str()` of an error is
its message without an `[Errno N]` prefix.

| Error | Meaning |
| --- | --- |
| `DeviceError` | The adapter reported a bus fault. `errno` follows the Linux I²C codes: `ENXIO` for an address NACK, `EAGAIN` for lost arbitration, `ETIMEDOUT` for a bus timeout, `EBUSY` for a busy bus, `EINVAL` or `EOPNOTSUPP` for a rejected request, `EPROTO` for a count error and `EIO` otherwise. It carries any reliable partial read data. |
| `UnsupportedOperationError` | The adapter or facade does not support the request; nothing was sent. `errno` is `EOPNOTSUPP`; it is also a `NotImplementedError`. |
| `NotFoundError` | The adapter, channel or chip select does not exist. A `FileNotFoundError` with `ENOENT`. |
| `TransportError` | USB communication failed, or the adapter sent a malformed report while opening (`EIO`). |
| `CompletionUnknownError` | The operation may or may not have executed (`EIO`). |

A `TransportError`, a `CompletionUnknownError` or an interruption invalidates
the `SMBus` or `SpiDev` object. Check the peripheral before continuing.
Reopening does not prove that earlier work has finished. Exclude old Output
and late Input, and establish the required physical safety before reuse. A
`DeviceError` for an adapter `INTERNAL` fault blocks the channel until the
channel or adapter is reset. Errors also carry recovery details; see the
[development guide](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/DEVELOPMENT.md#error-details).

## Command-line tool

### Adapter commands

```sh
ohbp device list
ohbp device info
ohbp device reset [--device PATH] [-y]
```

`device list` shows candidate HID paths without opening them; a listed path
is not yet a verified adapter. Paths are
printed as JSON strings; pass the path without the quotes as `--device PATH`.
Paths are not serial numbers and can change after a replug or reset. Without
`--device`, commands use the only adapter and fail if there are none or
several.

`device info` reads the adapter's identity and channel information only.
It shows each channel's state and current clock, which may differ from the
firmware's startup rate; fields the adapter does not report are shown as
`not reported`.

`device reset` asks for confirmation, then requests an adapter reboot. Use it only
when no other program uses the adapter, no earlier reset can still arrive, and
a board-wide reset is safe for every attached device, including SPI selects;
`-y` confirms these conditions.
The command submits one reset and reports acceptance, not reboot completion.
Exit code 0 means the write was accepted; an uncertain write returns 1 and
must not be retried automatically. A timed-out write may still execute, and
native cleanup can block. No automatic rediscovery, return timeout or reset
recovery API is provided.

After reset, close the old handle. Before further bus work, the caller must
re-identify the same physical adapter and confirm `Ready` through fresh
acquisition. When acceptance is known, that confirmation proves restart;
when acceptance is uncertain, a new session or `Ready` does not prove that
the reset executed. Identity fields alone cannot distinguish identical
adapters; use a board-specific procedure and keep other identical adapters
detached. Never replay a potentially executed bus operation.

### I²C commands

```sh
ohbp i2cdetect -y 0
ohbp i2cget --i2c-rate-hz 100000 -y 0 0x50 0x10
ohbp i2cset --i2c-rate-hz 100000 -y 0 0x50 0x10 0xab
ohbp i2ctransfer --i2c-rate-hz 100000 -y 0 w1@0x50 0x10 r2
```

`I2CBUS` (here `0`) is the adapter's I²C channel number, not a Linux
`/dev/i2c-*` bus. The commands ask for confirmation before sending; `-y`
skips the prompt. Without `--i2c-rate-hz`, the channel's current rate is used.

* `i2cget` reads a raw byte, a register byte (`b`, default), a word (`w`) or an
  I²C block (`i`, 1–32 bytes, default 32).
* `i2cset` writes a short write (no value or `c`), a register byte (`b`), a
  word (`w`) or an I²C block (`i`). Words are little-endian.
* `i2ctransfer` runs one read, one write, or one write followed by a read at
  the same address. Later descriptors may omit the address to reuse it.
* `i2cdetect` probes `0x08`–`0x77` (narrow with `--start-address` and
  `--end-address`) using write-direction probes, or read-direction probes with
  `--probe-mode read`. A hexadecimal cell means ACK, `--` means NACK and `??`
  means no confirmed result before the scan stopped; that probe may still
  have executed. The adapter must advertise the probe direction.

Results are printed as `0x`-prefixed bytes. If an operation fails after
reliable data was read, the data is printed before the error.

Not supported: `i2cdump`, `-f`, `-a`, PEC, SMBus block modes, `-r`, `-m`, `-b`,
write-data suffixes and longer message sequences.

### SPI command

```sh
ohbp spidev_test -y --channel 0 --cs 0 \
  --spi-cs-polarity-mask 0 --no-external-selects 0 \
  -s 1000000 -p '\x9f\x00'
```

`--channel`, `--cs` and `-p` are required. `--spi-cs-polarity-mask` must match
the board's chip-select wiring (`ohbp device info` shows the adapter's current
mask), and `--no-external-selects` confirms that nothing else drives the
channel's selects. The CLI never changes the adapter's polarity mask; a
mismatch is an error. `-D` selects an adapter path, not a spidev node.

* `-p` takes UTF-8 text and `\xHH` byte escapes; quote it for the shell.
* Mode defaults to 0; set it with `--mode 0`–`3` or with `-H`/`--cpha` and
  `-O`/`--cpol`. `-L` requests LSB-first and `-C` expects an active-high
  select.
* `-s` is a speed ceiling; without it, the current clock is used. The rate
  actually used is printed to stderr.
* `-b` accepts only 8; `-d` and `-w` accept only 0.
* Received bytes are printed as hexadecimal; `-v` prints sent and received
  bytes.

Not supported: file input/output, default test patterns, loopback, three-wire,
no-CS, ready, multi-lane, repeated transfers and nonzero delays.

### Board configuration file

Bus commands can load saved board settings:

```json
{
  "version": 1,
  "device": "backend-path",
  "i2c": {"0": {"rate_hz": 100000}},
  "spi": {"0": {"polarity_mask": 0, "external_selects": "none"}}
}
```

```sh
ohbp i2cdetect --config board.json --confirm-board -y 0
```

`--confirm-board` is required to confirm that the board matches the file; `-y`
does not confirm it. With several adapters, `--device PATH` is still required.
Command-line rates override the file; device paths and SPI masks must agree.
Update `device` if the path changes after a reset or replug. The file must be
UTF-8 JSON of at most 64 KiB.

### Exit status

`0` on success, `1` for device, transport, capability, validation and declined
confirmation errors, `2` for invalid arguments and `130` when interrupted.
If the reader of standard output closes it, for example `| head -1`, `ohbp`
stops writing and exits with `1`. Other output write failures are reported
and also exit with `1`. An `i2cdetect` scan stops at the first write that
fails.
Error messages suggest next steps for common failures.

## Platform notes

The library and CLI behave the same on Linux, Windows and macOS. Adapters are
selected by their OpenHIDBus HID usage, not by VID/PID. On Linux, the `hidapi`
package's `hidraw` module is used and the kernel HID driver stays attached.
Automated tests run on all three systems without an adapter, and no adapter
has yet been tested on Windows or macOS; see the
[development guide](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/DEVELOPMENT.md#evidence-gaps).

## More documentation

* [Development guide](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/DEVELOPMENT.md):
  native API, deadlines, recovery and reset, backend behavior and
  contributing.
* [Protocol](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md)
  and [host reference](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-host.md).
* [Recovery and hardware-safety guidance](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/design/host-architecture.md#normal-operation-and-recovery-guidance).
* [Issues](https://github.com/djwinter29-oss/openhidbus/issues) and
  [security reporting](https://github.com/djwinter29-oss/openhidbus/blob/main/SECURITY.md).

## License

Copyright 2026 Ji Dong.

Licensed under [Apache-2.0](https://github.com/djwinter29-oss/openhidbus/blob/main/LICENSE).
