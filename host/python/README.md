# OpenHIDBus for Python

`openhidbus` is the Python host for [OpenHIDBus](https://github.com/djwinter29-oss/openhidbus/tree/main/), a vendor-neutral
USB HID protocol for I²C and SPI master adapters. It provides:

* an SMBus-style I²C API and a spidev-style SPI API over explicit channel
  objects;
* the `ohbp` command-line tool, with `i2c-tools`-style I²C commands,
  `spidev_test`-style SPI transfers and adapter discovery, information and
  reset commands;
* hardware-independent protocol codecs and type information (`py.typed`).

The APIs resemble `smbus2` and `spidev`. By design, programs import `SMBus`
and `SpiDev` from `openhidbus`, so the package can be installed alongside the
upstream `smbus2` and `spidev` packages without replacing them. It is not a
drop-in replacement: unsupported calls fail explicitly.

## Requirements

* Python 3.10 or later.
* For hardware access, the optional [`hidapi`](https://pypi.org/project/hidapi/)
  binding, version 0.15 or later.
* An adapter running OpenHIDBus firmware that implements the current
  [protocol](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md). The
  [reference firmware](https://github.com/djwinter29-oss/openhidbus/tree/main/firmware) targets RP2040 and RP2350 boards.

The library and CLI work the same on Linux, Windows and macOS.

## Installation

```sh
python3 -m pip install 'openhidbus[hid]'
```

Install `openhidbus` without the `hid` extra to use only the codecs and
channel interfaces. The package version comes from the project's release tag
and is available as `openhidbus.__version__`.

## Quick start

List adapters and show their identity and channel information. These commands
only read from the adapter:

```sh
ohbp device list
ohbp device info
```

Read a register over I²C channel 0 at 100 kHz:

```sh
ohbp i2cget --i2c-rate-hz 100000 0 0x50 0x10
```

The same read from Python, as with `smbus2`. The bus number is the adapter's
I²C channel number, and the channel keeps its current rate:

```python
from openhidbus import SMBus

with SMBus(0) as bus:
    value = bus.read_byte_data(0x50, 0x10)
```

To set the rate, open the channel explicitly and wrap it:

```python
from openhidbus import SMBus, open_adapter
from openhidbus.i2c import open_i2c_channel

with open_adapter(unverified_bus_io=True) as adapter:
    channel = open_i2c_channel(adapter, 0, rate_hz=100_000)
    with SMBus(channel) as bus:
        value = bus.read_byte_data(0x50, 0x10)
```

`open_adapter()` without arguments opens a read-only session for discovery and
status. When more than one adapter is connected, pass `--device PATH` to the
CLI, a selector to `open_adapter`, or `adapter=` to `SMBus` and `SpiDev`.

## Safety

* By design, like `i2c-tools` and `spidev_test`, a session does not track
  what earlier programs did. Bus access uses this *unverified history* and
  leaves the decision to you: make sure the adapter and bus are in the state
  your operation needs. If an earlier program may have left a request
  unfinished, its response could be mistaken for a new result; start a new
  session with `ohbp device reset` or a replug first.
* Only one program may use an adapter at a time. The library cannot stop
  other software, including WebHID clients, from opening it.
* Accessing a peripheral can change its state, even for a read. Choose bus
  rates that are safe for every attached device.
* The library never retries or resets automatically. `ohbp device reset`
  requests a firmware System Reset, which reboots the adapter and interrupts
  every channel; use it only when a board-wide reset is safe. The host never
  resets USB itself.

## Documentation

* [Protocol](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md): the wire contract.
* [Host reference](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-host.md): generic host
  handling.
* [Shared host policy](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/design/host-architecture.md#normal-operation-and-recovery-guidance):
  recovery and hardware-safety boundaries.
* [Development guide](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/DEVELOPMENT.md):
  source layout, checks and test evidence.
* [Issues](https://github.com/djwinter29-oss/openhidbus/issues) and
  [security reporting](https://github.com/djwinter29-oss/openhidbus/blob/main/SECURITY.md).

The rest of this document is the API and CLI reference.

## Library overview

Public API types are also exported from `openhidbus`. Device Identity decoding
validates and exposes the adapter `session_id`; I²C/SPI INFO decoding rejects
snapshots from a different session with `SessionMismatchError`, which requires
rediscovery before bus I/O. HID framing, the shared 10-byte channel-stream
header, control-response validation, and Device Identity live in
`openhidbus.codecs`. Bus-specific codecs remain in `openhidbus.i2c` and
`openhidbus.spi`.

The hardware-independent `I2cClock`, `SpiClock`, and `SpiConfiguration`
codecs encode control requests and validate their responses. The HID wrappers
in `openhidbus.i2c` and `openhidbus.spi` perform the I/O and verify subsequent
INFO reports; the session coordinates request frames and responses.
The `openhidbus.spi.verify_spidev_settings` helper checks a validated SPI INFO
snapshot against a caller-supplied trusted board-wide polarity mask and the
automatic-select, four-wire, zero-delay profile. The caller must
ensure the snapshot is current; the helper does not read or change the device.

The internal request tracker reserves sequences per channel, reassembles
interleaved Input reports and passes complete responses to the request codec.
Each channel serializes its own clock/configuration and bus operations. Different
channels can have outstanding requests concurrently; one serialized HID reader
routes Input reports to the matching channel and sequence. Direct adapters
verify control-command INFO and treat malformed or lost responses as unknown
completion. Use one session per adapter in an application and share it among
channel handles. The user must prevent other application instances or software,
including WebHID clients, from accessing the same interface while it is in use.
The library cannot control those clients; competing access can disrupt traffic
or leave outcomes uncertain. The Linux transport does not coordinate other
processes or reserve exclusive use of the adapter. `adapter.read_system_status()`
reads and validates the System Reset Feature report without writing. An
observed `SystemStatus.REBOOTING` blocks Output on the existing session and
requires rediscovery; reading `READY` does not undo that restriction.

## I²C library

`SMBus(bus)`, `SMBus(bus=N)` and `open(bus)` open I²C channel `bus` of the only
connected adapter; `/dev/i2c-N` is accepted as channel N. With several
adapters, pass `adapter=` with a selector from `discover_adapters()` or an
open `HidAdapter`; otherwise opening fails before any bus I/O. The facade
opens the adapter for bus I/O without history checks, like `smbus2` on Linux,
and uses the channel's current rate. `SMBus` can also wrap an already-open
`I2cChannel`. It owns the channel and closes it on context exit. `SMBus` and
`SpiDev` objects that open the same adapter themselves share one session,
which closes when the last of them closes or is garbage-collected; a
supplied adapter stays open. Opening without `adapter=` checks the connected
adapters each time. It provides byte, word, SMBus process call and block write,
and fixed-length I²C block methods, plus raw `read`, `write`, and `write_read`
methods. `I2cMessage` (also exported as `i2c_msg`) and `i2c_rdwr` support
one read, one write, or one same-address write followed by a read. Register
reads are single combined transfers, and word data uses SMBus little-endian
order. When constructing `I2cMessage` directly, pass nonempty `bytes` and a
boolean `reading` flag. A request longer than the channel's advertised
`max_write` or `max_read` is rejected with both lengths before anything is
sent.
Only explicit `write_quick` and `read_quick` calls issue address
probes. Seven-bit addresses outside `0x08..0x77`, unsupported combined
transfers and out-of-limit requests are rejected before submission. No
operation is split or retried.

The native channel similarly uses `probe_write` and `probe_read`; an empty
`transfer` is rejected rather than interpreted as a probe.
Use `I2cAddress.seven_bit(0x50)` or `I2cAddress.ten_bit(0x50)` from
`openhidbus` to select the address mode explicitly. These values address
different targets. Plain integers always mean seven-bit addresses. Ten-bit
operations require advertised support, and read-direction probes are always
seven-bit. The SMBus facade and CLI remain seven-bit only.
`probe_read` and `read_quick` can leave a target holding SDA low and block the
whole bus even if INFO reports ready. An ACK does not identify a device, and a
bus error or timeout does not prove that none is present. If later operations
keep returning `BUS_BUSY`, stop probing and follow a board-specific recovery
procedure; an adapter or USB reset is not guaranteed to free the bus. See the
[host guidance](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-host.md#i2c-sentinel-transfers).

Both native bus channels offer `read_info()` for a validated snapshot. Reading
INFO does not establish stream synchronization or clear pending recovery.
Its `set_clock(rate_hz)` explicitly sends and verifies a clock command and
returns the accepted rate and verified INFO in `I2cClockResult`. An INFO
failure raises an error carrying `control_result`; it does not replay the
command. Setting the clock does not reserve it. An I²C handle opened with an
explicit rate uses that rate for each operation; without one, it uses the
current validated channel clock under the channel gate. Native transfer,
counted read, and probe calls accept a per-operation `rate_hz` that overrides
the handle default for that call only. `transfer_result()` returns successful
write progress and read bytes; `transfer()` returns just the bytes.
`read_counted()` uses the channel's advertised capacity and returns Count
along with the read bytes. Peer errors still raise `DeviceError` with
reliable progress.

```python
from openhidbus import SMBus
from openhidbus.i2c.channel import I2cChannel

def read_register(channel: I2cChannel) -> int:
    with SMBus(channel) as bus:
        return bus.read_byte_data(0x50, 0x10)
```

The function accepts an implementation of the channel interface. The built-in
HIDAPI adapter enables channel access with `unverified_bus_io=True` after
discovery checks; default `open_adapter()` remains read-only. Unverified access
can mistake an old response for a new result, and old requests may still execute.

`read_block_data` maps one command-byte write to an OHBP count-prefixed read;
it returns the data bytes without Count. It raises
`SMBusBlockLengthError` for a valid result longer than SMBus's 32-byte limit,
preserving both Count and data. `read_quick` performs an explicit
read-direction probe. Neither method substitutes another operation when its
capability is absent. `SMBusBlockLengthError` is raised after a successful bus
operation and does not invalidate the channel.
`process_call` writes a command and little-endian word, then reads a
little-endian word in one combined transaction. `write_block_data` writes a
command, count and 1–32 data bytes in one transaction. Channel transfer limits
include the command and count bytes. `block_process_call` writes a command,
count and 1–32 data bytes, followed by a count-prefixed read in the same
transaction; it requires both combined-transfer and count-prefixed-read support.
It preserves successful responses longer than 32 bytes in
`SMBusBlockLengthError`, rather than truncating them.

As with `smbus2` on an adapter without PEC, `pec` reads `0`, while
`enable_pec` and assigning `pec` raise `UnsupportedOperationError` without bus
activity. `force` is accepted and ignored because no kernel driver can claim
an address on the adapter.

The `i2c_msg` name aliases this project's `I2cMessage`. It provides `addr`,
`flags` (`0x0001`, Linux `I2C_M_RD`, for a read), `len`, iteration and
`bytes()`, but not the upstream ctypes `buf` pointer. The facade does not provide ten-bit addresses, or host-notify semantics. Fixed block lengths are limited to
1–32 bytes and to the channel's advertised limits.
`funcs` provides a conservative Linux-compatible SMBus functionality bitmask
derived from the supplied channel, not a Linux ioctl result. Block flags require
capacity for the full 32-byte API limit; smaller transfers can still work.
It does not advertise unrestricted I²C message lists, PEC or ten-bit addressing.

As with `smbus2` and `spidev`, bus and transport failures are `OSError`
subclasses, so `except OSError` handlers keep working. `DeviceError.errno`
follows the Linux I²C fault codes: `ENXIO` for an address NACK, `EAGAIN` for
lost arbitration, `ETIMEDOUT` for a bus timeout, `EBUSY` for a busy bus or
resource, `EINVAL` or `EOPNOTSUPP` for a rejected request, `EPROTO` for a count
error and `EIO` otherwise. `TransportError` and `CompletionUnknownError` use
`EIO`. Opening an adapter, channel or chip select that does not exist raises
`NotFoundError`, a `FileNotFoundError` with `ENOENT`, as upstream does for a
missing device node. `str()` of these errors is the OpenHIDBus message without an
`[Errno N]` prefix.

`DeviceError` exposes the peer status, confirmed write count (which can be
`0xffff` when unknown), and reliable partial read data. `TransportError` and
`CompletionUnknownError` are distinct from local validation and device errors.
A `COUNT_ERROR` is surfaced as `DeviceError` with the received Count byte.
For `INTERNAL` (`0x15`), `DeviceError` reports that the outcome is unknown
and a safe state was not established. This is a valid peer response, not a
lost response; channel implementations must honor the inhibited state and
the documented recovery rules. The library does not reset automatically.
`UnsupportedOperationError` is also a built-in `NotImplementedError`, so
callers may catch either the package-specific type or Python's standard
not-implemented exception.
After an error, the HID channel attempts to read INFO. If it succeeds, the
exception carries `channel_info`; if the read fails, the original error is
preserved and the read failure is recorded in `cleanup_errors`. A later call
on the same handle checks fresh INFO before issuing another operation. Neither
the status read nor reopening proves that earlier work was rolled back or
stale traffic excluded. The library never automatically retries or resets.

After a clock or SPI configuration command returns `BUS_TIMEOUT` or
`BUS_ERROR`, the next caller-requested operation first checks fresh INFO
against the prior state, clock and applicable SPI settings. The channel stays
blocked if those values cannot be confirmed or the channel is not usable.
`INTERNAL`, an unknown control outcome and unresolved delivery remain blocked.
This check does not establish that the bus or attached devices are safe.

A ready INFO state does not show whether an earlier request is still busy.
While it is busy, the adapter can drop a later request. A delayed response with
different correlation fields causes another transport failure; a response
that matches a later request can be mistaken for it. Choosing to continue
does not synchronize the stream.

A later explicit bus operation may perform clock or SPI configuration
preparation if its current INFO requires it; a preparation already confirmed
by INFO is not repeated unnecessarily.
Once a channel operation is called, an unexpected exception is wrapped as
`CompletionUnknownError`, preserving the original as its cause. Channel
implementations must raise `UnsupportedOperationError` only when no bus
transfer was submitted, and `DeviceError` only for a valid peer response;
these exceptions remain distinct. Validation performed by the facade before
the channel call is also distinct.
The facade preserves a control response carried as `control_result`. When
`bus_operation_not_submitted` is true, the native channel did not submit the
requested dependent transfer or exchange because preparation failed or the
operation was refused before submission. This does not say that a preparation
command or earlier traffic had no effect; false does not establish that the bus
operation was submitted.
If an automatically prepared clock command was accepted and its INFO check
completed before a later transfer or exchange failed, the exception carries
`confirmed_clock_result`: an `I2cClockResult` or `SpiClockResult` with the
accepted rate and verified INFO snapshot. It is separate from `control_result`,
which reports a response whose required INFO check is incomplete. Reusing the
current clock does not produce a clock result. The snapshot does not reserve
the clock or exclude stale traffic under unverified history.
An existing `CompletionUnknownError` is re-raised. If the call is interrupted
or cancelled, the original interruption is re-raised, but completion may be
unknown. Neither case retries the operation.
If the dispatcher has already committed a response when it catches the
interruption, it attaches the decoded response as `request_result` to the
exception. Any required post-command INFO check still applies.
If cleanup or channel invalidation also fails, the original exception remains
primary, and its `cleanup_errors` tuple contains the additional exceptions.
The library logs the failure type without logging payloads. A failure during
invalidation means other users of that channel may not have been stopped;
resolve concurrent use before another operation. A cleanup failure without an
earlier exception is raised directly.

## SPI library

The native `SpiChannel.exchange` also accepts `half_duplex=True` and a `fill`
byte. With both write and read counts, half duplex writes first and then reads
under one select interval; full duplex remains the default. A `SpiSettings`
value can request three-wire mode and supported delays for that exchange. Its
polarity mask must match the board declaration supplied when opening the
channel. The caller must know the board's bidirectional wiring; the adapter
does not establish that the peripheral or wiring is suitable. A combined
three-wire exchange requires half duplex. External selection remains
unsupported. `board_polarity_mask` is the declared wiring;
`capabilities.cs_high` reflects the latest validated INFO configuration.
Without an explicit `SpiSettings`, exchanges retain the current configuration;
if its polarity conflicts with the board declaration or external selection is
enabled, they fail rather than changing it.
Standalone `set_config(settings)` and `set_clock(ceiling_hz)` send and verify
their commands and return the accepted values and verified INFO. They do not
reserve those settings for a later exchange. An INFO failure raises an error
carrying `control_result`; the library does not replay the command.
After a configuration command has been accepted and its INFO check completed,
an error in a later part of the same exchange carries
`spi_configuration_result`, a `SpiConfigResult` containing the accepted
settings and that INFO snapshot. It is separate from any later control result
or error. Under unverified history, neither the response nor snapshot excludes
stale traffic; the snapshot is not a reservation or proof of current settings.

`SpiDev(bus, client)`, `open(bus, client)` and `open_path("/dev/spidevB.C")`
open SPI channel `bus` of the only connected adapter and use chip select
`client`; pass `adapter=` when several adapters are connected. As with Linux
spidev, the facade assumes no other device drives the channel's selects, and
it uses the adapter's current chip-select polarity unless `cs_polarity_mask=`
gives the board wiring. `cshigh` starts from that polarity. `SpiDev` can also
wrap an already-open `SpiChannel` and chip-select number. It owns the channel
and shares the adapter session as `SMBus` does.
Without an explicit speed, it uses the current validated INFO clock. The channel
implementation prepares and verifies the clock when required as part of the
serialized exchange. A ready channel with no requested speed needs no clock
command; state 3 still requires one.

```python
from openhidbus import SpiDev
from openhidbus.spi.channel import SpiChannel

def read_id(channel: SpiChannel) -> list[int]:
    with SpiDev(channel, 0) as spi:
        spi.mode = 0
        spi.max_speed_hz = 1_000_000
        return spi.xfer2([0x9f, 0x00])
```

`xfer`, `xfer2`, and `xfer3` each perform one full-duplex exchange;
`readbytes` uses fill byte `00` and `writebytes` / `writebytes2` write only.
As in `spidev`, `xfer` and `xfer2` store the received bytes in a list argument
and return it, return a tuple for a tuple argument and a new list otherwise;
`xfer3` returns a tuple. Unlike upstream, `xfer` keeps chip select asserted
for the whole exchange instead of releasing it between blocks; see the
[compatibility profile](https://github.com/djwinter29-oss/openhidbus/blob/main/host/api-profiles.md#python-spidev).
Requests exceeding advertised limits are rejected, never split. Modes,
bit order, and the expected fixed chip-select polarity are checked against
capabilities. Only 8-bit words and zero explicitly requested delay are
supported; existing channel delays are retained. Current three-wire settings
cannot be used for a full-duplex exchange; that operation raises
`UnsupportedOperationError` before submission. Set `cshigh`
to `True` for an advertised active-high select. Unsupported settings such as
`no_cs`, `threewire`, `loop`, `read0`, and `mosi_idle_low` read `False` and
accept `False`; assigning `True` raises `UnsupportedOperationError`.

`max_speed_hz` sets the ceiling for subsequent operations; a nonzero
per-transfer speed overrides it for that exchange only. The property reads
the last committed rate after a successful exchange, or the requested
ceiling before one. `committed_speed_hz` is `None` until an exchange succeeds.
`SpiDev()` creates an unbound instance; `open` or `open_path` binds it. There
is no `spidev` import name; this is a similar API, not source compatibility
with upstream.

## CLI

The CLI calls the same library and defaults to the built-in HIDAPI adapter; it
has no external module/factory option. Install the optional HID dependency
with
`python3 -m pip install 'openhidbus[hid]'`. `--device` accepts a literal
HID backend path, and may be omitted only
when exactly one OHBP interface is found. The `I2CBUS` positional argument
selects an OHBP channel, not a Linux `/dev/i2c-*` device.

List candidate adapter selectors without opening an interface or issuing bus
commands, then inspect an adapter's identity and available channel INFO:

```sh
ohbp device list
ohbp device info
ohbp device reset [--device PATH] [--timeout SECONDS] [-y]
```

`ohbp --version` prints the installed package version.

Paths are displayed as JSON strings to escape terminal controls; pass the
decoded path, without JSON quotes, as `--device PATH`. Use a listed path when
multiple adapters are present. Without `--device`, commands select the only candidate; they fail
when none or more than one is found. The list shows HID candidates, not
validated adapter identities. Paths can change or be reused after a
disconnect; recheck the selected device and board before bus access or reset.
They are not serial numbers or proof of identity. `device info` is a discovery
snapshot, not proof of descriptor conformance or a safe session for bus
traffic.

`device reset` sends one firmware System Reset after confirmation. Use it only
when no other program uses the adapter, no earlier reset can still arrive and
a board-wide reset is safe for every attached device, including SPI selects;
`-y` asserts these conditions. The adapter interrupts every channel, reboots
and re-enumerates on USB. The command waits up to `--timeout` seconds (default
5, at most 60) for the adapter to return. It follows a changed HID path only
when exactly one candidate is present, and reports success only after the
returning adapter has matching identity fields, a new session ID and `Ready`
status. Device Identity has no serial number, so this confirms a compatible
adapter, not the same physical unit; keep other identical adapters detached.
If the write outcome is uncertain or the return is not confirmed, the
command exits 1 and does not repeat the reset; check the adapter or reconnect
it. The command is available on Linux, Windows and macOS. Before the write,
the backend validates the report-descriptor profile against Device Identity;
on Windows, HIDAPI reconstructs that descriptor from OS-parsed report
capabilities. Windows and macOS reset is covered by fake-backed tests only.

Bus commands also accept an explicitly named JSON configuration file:

```json
{
  "version": 1,
  "device": "backend-path",
  "i2c": {"0": {"rate_hz": 100000}},
  "spi": {"0": {"polarity_mask": 0, "external_selects": "none"}}
}
```

For example, `ohbp i2cdetect --config board.json --confirm-board -y 0` uses
the saved rate only after the user confirms the board matches its settings.
With multiple candidates, the command also requires `--device PATH`; the
saved path does not select an adapter. Command-line rates override
the file; device paths and SPI masks must agree. Saved board settings require
the device path in the file and `--confirm-board` whenever they are used.
A device path can change when the adapter re-enumerates after a reset, a
replug or a host restart; update the saved `device` value to the new path
after confirming the board.
`-y` does not confirm the board.

Bus commands open directly without a reset.

```sh
ohbp i2cdetect -y 0
ohbp i2cget --i2c-rate-hz 100000 -y 0 0x50 0x10
ohbp i2cset --i2c-rate-hz 100000 -y 0 0x50 0x10 0xab
ohbp i2ctransfer --i2c-rate-hz 100000 -y 0 w1@0x50 0x10 r2
ohbp i2cdetect --i2c-rate-hz 100000 -y 0
```

`--device PATH` is optional when exactly one OHBP adapter is present.
`I2CBUS` is the OHBP I²C channel number, not a Linux
`/dev/i2c-*` bus. I²C commands ask for confirmation before sending bus
transactions; `-y` skips the prompt. `--i2c-rate-hz` specifies the intended
clock rate. If omitted and no rate is configured, the CLI uses the current
clock when each operation begins. Inspect the reported rate with `ohbp device
info`. It can be a previously changed rate, not the firmware's startup rate.
The user must ensure the chosen rate is safe for every attached
peripheral. Accessing a peripheral can change its state, even for a read.
Bus commands use unverified history without a per-command warning. Old
requests may still execute, and stale responses can be mistaken for current
results, even apparent success. Random initial sequence numbers reduce some
collisions but cannot prove synchronization. The CLI reports detected errors
without automatically retrying; users must coordinate access and decide whether
another operation or board-specific recovery is safe. For common bus failures,
the CLI reports relevant next steps; it does not automatically retry or reset.
The CLI exposes System Reset only as the confirmed `device reset` command and
does not expose channel reset; the library operations require the evidence
objects described below. The
[shared host policy](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
describes the recovery and hardware-safety boundaries.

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
If an operation fails after receiving reliable read bytes, those bytes are
printed individually and the command exits with an error. Diagnostics identify
partial data and unknown write progress.

`i2cdetect` probes addresses `0x08` through `0x77` by default, using one
write-direction address probe per address. `--start-address` and
`--end-address` narrow the range. `--probe-mode read` explicitly selects
read-direction probes instead; some targets may hold SDA low after ACK and
block the bus. Results appear one address at a time. A hexadecimal table cell
indicates ACK, `--` indicates ADDRESS_NACK, and `??` indicates an address
without a confirmed result when the scan stops; the interrupted probe may have
executed. The scanner never substitutes a probe mode or retries.
Only scan buses whose attached peripherals are known to tolerate the selected
probe. An ACK does not identify a device. The adapter must advertise the
requested probe direction; the default RP2350 firmware does not advertise probes.

This is a subset, not a drop-in replacement for i2c-tools: Linux bus names,
`i2cdump`, force access (`-f`), reserved addresses (`-a`), PEC, SMBus block
modes, read-back (`-r`), masks (`-m`), binary output (`-b`), write-data
suffixes and arbitrary message sequences are not supported. Unsupported
requests fail without bus I/O; no transaction is split or retried.

For SPI, `spidev_test` accepts a subset of the Linux utility's options:

The CLI requires a board-wide select polarity mask and confirmation that the
channel has no external selects. It preserves current settings and rejects a
polarity mismatch rather than changing the mask. A wrong mask can select
another peripheral. Verify the polarity of every select on the channel,
including unused selects.

```sh
ohbp spidev_test -y --channel 0 --cs 0 \
  --spi-cs-polarity-mask 0 --no-external-selects 0 \
  -s 1000000 -p '\x9f\x00'
```

`-D` selects an adapter path, **not** a Linux spidev device node. `--channel`
and `--cs` identify the OHBP channel and select line. Unlike
Linux `spidev_test`, channel, select and payload (`-p`) are required: the CLI
does not send a default test pattern. Like the I²C commands, `spidev_test`
asks for confirmation before opening the adapter; `-y` / `--yes` skips the
prompt. `-p` accepts literal text and `\xHH`
byte escapes; quote the argument to prevent the shell from interpreting it.
Literal text is encoded as UTF-8; byte escapes specify individual bytes.

Mode defaults to 0; `-H` / `--cpha` and `-O` / `--cpol` set its phase
and polarity bits. Alternatively, `--mode 0` through `--mode 3` explicitly
selects a mode and cannot be combined with those flags. `-L` / `--lsb`
requests LSB-first and `-C` / `--cs-high` expects an active-high select;
both are checked against the channel capabilities. `-b` / `--bpw` accepts
only 8, and `-d` / `--delay` and `-w` / `--word-delay` accept only 0.
The speed is a ceiling. If `-s` / `--speed` is omitted, the CLI prints a
validated clock snapshot and uses the current SPI clock at exchange time. It
may differ from the startup rate or the printed snapshot. Check that it is
safe for the connected peripherals.
The CLI still prepares the clock and prints the committed value to stderr.
By default received bytes are printed as lowercase hexadecimal on stdout; `-v` /
`--verbose` explicitly prints the transmitted and received bytes instead.

This is not a drop-in replacement for Linux `spidev_test` or `spi-tools`.
File input/output, automatic test patterns, loopback, three-wire, no-CS,
ready, multi-lane, repeated transfers and requesting nonzero delays are unsupported.
Requests exceeding advertised limits fail rather than being split, and failed
operations are not retried.

Parser errors exit 2; an interruption exits 130; device, transport, capability, validation, and
declined-confirmation errors exit 1. `device info` reads HID identity and
channel INFO only; it does not reset or probe the adapter. `device reset` exits
0 only after the returning adapter is confirmed.

The Python API can keep one unverified session open across multiple operations:

```python
from openhidbus import SMBus, open_adapter
from openhidbus.i2c import open_i2c_channel

with open_adapter(unverified_bus_io=True) as adapter:
    with SMBus(open_i2c_channel(adapter, 0, rate_hz=100_000)) as bus:
        value = bus.read_byte(0x50)
```

The CLI cannot prevent other HID programs from accessing the adapter; do not
use other bus tools concurrently.

I²C/SPI operations are single transactions, are not split or retried, and
unknown completion is reported explicitly. An uncertain I²C clock, SPI clock,
or SPI configuration outcome blocks further use of that channel in the
session rather than replaying the preparation. An Input read that overlaps
another channel's END handoff may be rejected when the observation order
cannot be established; that channel remains blocked rather than attributing
the response. If the required INFO check fails after a successful control
response, the raised exception carries that response as `control_result`.
The CLI reports retained control status and any accepted clock, identifies a
dependent bus operation that was not submitted, and reports when INFO
confirmation remains incomplete. It gives fault-specific guidance for a
retained interrupted result as well as an ordinary device error.
Never use quick/probe operations
unless a known peripheral is connected and its behavior is understood.
Physical transaction behavior remains unverified until tested with identified
peripherals; basic adapter discovery does not prove peripheral compatibility.

## Platform notes

The library and CLI use the same checks and bus access on Linux, Windows and
macOS through HIDAPI 0.15 or later. On Linux, the backend uses the `hidapi`
package's `hidraw` module, which reports the usage fields needed to find the
adapter; the libusb-based `hid` module finds no candidates. Bus access needs
read/write permission on the selected `/dev/hidraw*` node. This project ships
no udev rule; grant narrow, administrator-managed access to the adapter rather
than making device nodes world-writable.

Native HID calls run in a child process, so Ctrl-C interrupts your program
rather than a blocked native call. `adapter.close()` waits for native I/O that
has already started; pass `native_wait_timeout=seconds` to bound that wait.
The [advanced reference](https://github.com/djwinter29-oss/openhidbus/blob/main/host/python/ADVANCED.md)
describes backend validation, deadlines, interruption, close behaviour and the
obligations of custom `I2cChannel` and `SpiChannel` implementations.

## License

Copyright 2026 Ji Dong.

Licensed under [Apache-2.0](https://github.com/djwinter29-oss/openhidbus/blob/main/LICENSE).
