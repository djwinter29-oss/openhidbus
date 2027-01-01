# OpenHIDBus for Python

`openhidbus` is the Python host for [OpenHIDBus](https://github.com/djwinter29-oss/openhidbus/tree/main/),
a vendor-neutral USB HID protocol for I²C and SPI master adapters. It provides:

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

The `ohbp` package owns wire encoding/decoding, typed Feature information and
I²C/SPI protocol execution. Its `AdapterHandle` exposes `read_identity()`,
`read_system_status()`, `read_i2c_info()` and `read_spi_info()`, plus native
channel-opening methods and byte-oriented report operations. The `adapter`
package selects/opens the device and owns authorized reset/re-identification;
`open_adapter()` returns its `HidAdapter` implementation. The `i2c` and `spi`
packages translate the SMBus/SpiDev APIs, without parsing OHBP reports.
The backend directly owns shared HID I/O. There is no adapter runtime package,
separate request tracker or second channel map. Bounded native waits, response
correlation and explicit recovery safeguards remain necessary. None of these
APIs bypasses the bundled backend's Output refusal.

See the [implementation status](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/implementation-status.md)
for implementation and verification gaps.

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

The equivalent named Feature operations are available in Python:

```python
from openhidbus import open_adapter
from openhidbus.ohbp import DeviceIdentity, SystemStatus

with open_adapter() as adapter:
    identity: DeviceIdentity = adapter.read_identity()
    reset_status: SystemStatus = adapter.read_system_status()
    if adapter.identity.i2c_count:
        channel_info = adapter.read_i2c_info(0)
```

`open_adapter()` opens the only adapter when no selector is supplied. It
raises `NotFoundError` if none are found, and reports ambiguity if several
are found. Use `open_adapter(selector)` to select explicitly. Discovery and
automatic selection belong to this opening layer, not the OHBP codecs.

The opened handle derives channel report IDs from validated Device Identity.
Typed reads return decoded information; `identity` retains the opened snapshot.
A fresh identity with a changed session or channel layout fences the old handle
and requires rediscovery rather than silently replacing that snapshot.
`open_i2c_channel(channel, rate_hz=...)` and
`open_spi_channel(channel, expected_cs_high, no_external_selects=...,
external_select_coordinator=...)` expose OHBP native channels. SPI opening
requires explicit board/select safety evidence. Channel Output remains refused
by the bundled backend.

The byte-oriented channel sends accept
only `send_i2c_channel(channel, command_stream)` and
`send_spi_channel(channel, command_stream)`, returning response bytes; no
request factories, verification callbacks or recovery flags are required.
The raw `write_adapter_feature(payload)` takes 63 bytes and returns the transport
result. OHBP defines and validates the System Reset wire command; the higher-layer
`HidAdapter.write_adapter_feature(payload, authorization=...)` interprets that
report as System Reset and requires explicit authorization. Calling the raw
protocol writer on this adapter cannot bypass the authorization policy.

Opening an adapter reads identity and reset status, not channel INFO.
`adapter.status` contains only `identity` and fresh `system_status`.
`adapter.i2c_info(channel)` and `adapter.spi_info(channel)` read that channel
on demand; they do not return adapter-cached snapshots. OHBP retains
the current validated INFO only in active shared channel contexts.
Normal Feature reads on an active channel also run its OHBP-owned validation;
invalid INFO raises explicitly and fences further channel work.
The adapter-wide `refresh()` scan and aggregate channel-status fields are removed.
The CLI's `device info` command explicitly reads channels when requested.

The `i2c` package exports `SMBus`, `I2cMessage` and `i2c_msg`; `spi` exports
`SpiDev` and `verify_spidev_settings`. Protocol models and native channel
implementation modules live under `ohbp`, not the wrapper packages. The
top-level `openhidbus` API continues to expose its supported model types.

See the [development guide](DEVELOPMENT.md#how-it-works) for typed reads, native
channels, raw command-stream semantics and reset authorization.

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

The native channels, `SMBus` and `SpiDev` expose the bounded API profiles, but
the current backend does not admit their Output. `open_adapter()` is
read-only. `open_adapter(bus_io=True)` requests channel access and fails with
`UnsupportedOperationError` until the backend proves both required safety
guarantees. Compatibility facades that open an adapter internally fail the
same way.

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
* `max_speed_hz` is a ceiling; a nonzero per-transfer speed overrides it for
  one exchange. After an exchange, `max_speed_hz` and `committed_speed_hz`
  report the rate the adapter used.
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
ohbp device reset [--device PATH] [--timeout SECONDS] [-y]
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
The return timeout defaults to 5 seconds and is at most 60 seconds. If the
restart cannot be confirmed, the command reports that manual intervention is
required before waiting for outstanding recovery or cleanup, which can take
indefinitely. A timed-out write may still execute. The command exits 0 only
when the adapter returns with a new session and reports `Ready` before the
return deadline.
It follows a changed path only when exactly one adapter returns, and it
cannot tell identical adapters apart, so keep others detached. If it
cannot confirm the reset, it does not try again and returns exit code 1 once
the outstanding recovery and cleanup finish.

Python callers of `wait_for_system_reset()` can catch
`SystemResetRecoveryTimeout` and observe its `completion` future for late
recovery and cleanup. Waiting for that future can block, and cancelling it
does not cancel native I/O. Process exit can prevent cleanup from finishing.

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
