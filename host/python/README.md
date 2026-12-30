# OpenHIDBus Python host

This project contains SMBus-style I²C and spidev-style SPI APIs, an `ohbp`
command-line frontend, OHBP codecs, and built-in HIDAPI device discovery.
The optional `hidapi` dependency provides HID access. Discovery is read-only.
CLI bus commands use unverified history by default, so old requests may execute
and responses may be stale.
The backend is a HIDAPI wrapper; it performs no OS-level USB reset. Recovery
uses the firmware System Reset, after which the adapter re-enumerates.
The package is not an `smbus2` / `spidev` drop-in replacement.

The [OHBP specification](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md#i²c-transfer)
defines optional count-prefixed I²C reads and read-direction probes. The Python
SMBus facade implements `read_block_data` and `read_quick` when the supplied
channel advertises the corresponding features and provides those operations.
`read_quick` is an OpenHIDBus extension, not an upstream `smbus2` method.

The [protocol](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-protocol.md) defines the wire
contract; the [host reference](https://github.com/djwinter29-oss/openhidbus/blob/main/docs/reference/openhidbus-host.md)
describes host handling.

## Project outline

The [Python host implementation status](implementation-status.md) describes the current
implementation, its remaining design targets and its relationship to the
shared host architecture. Neither document claims protocol conformance.

| Component | Current scope |
| --- | --- |
| Python library | SMBus-style I²C and spidev-style SPI facades over channel interfaces; optional I²C sentinel forms are capability-gated |
| CLI | `device list`, `device info`, confirmed `device reset`, I²C/SPI commands and bounded `i2cdetect` |
| Codecs | Shared stream headers, HID report framing and Device Identity; I²C and SPI codecs live with their bus APIs |
| Host session and HID backend | HID discovery and Feature reports, session lifetime and generic channel dispatch |
| Tests | pytest tests using fake channels; no USB device or native HID library is required |
| Packaging | Hatchling with hatch-vcs: the version comes from the repository's `vX.Y.Z` release tag (untagged builds get a development version), and `openhidbus.__version__` reads the installed metadata (`0.0.0-debug` when not installed); `pyproject.toml` defines the package, Python requirement, test extra and `ohbp` entry point; not published on PyPI |

The CLI calls the library rather than implementing transactions itself. The
shared codecs remain usable without importing the optional HIDAPI binding.
The adapter package composes the host session with the adapter information
component for identity and status snapshots. Bus-specific I²C and SPI wrappers
own channel commands above the raw HID transport.

The I²C and SPI packages share channel interfaces, capabilities, input
validation and a bus-specific API facade (`SMBus` or `SpiDev`). I²C additionally has an `I2cMessage` type. Each bus package groups its pure
INFO and capability models in `info.py`, and its command and response codecs
in `commands.py`. Both packages own their host channel wrappers; session and
backend modules depend on neither bus package nor CLI.

The CLI composes the bus APIs with the adapter facade; it does not import the
session or backend. `adapter/information.py` owns decoded I²C/SPI status and
uses the shared session for Feature reports. `session/` owns connection
lifetime, generic channel dispatch and reset authorization;
`backends/hidapi.py` integrates HIDAPI discovery and Feature reports.
`codecs.py` contains pure shared report and stream codecs. These boundaries do
not mean every target in the host architecture is implemented.

```text
host/python/
├── pyproject.toml              Package, build, test and CLI configuration
├── src/openhidbus/
│   ├── i2c/
│   │   ├── channel.py
│   │   ├── commands.py          Pure I²C clock and transfer codecs
│   │   ├── host_channel.py      I²C commands over session channels
│   │   ├── info.py              I²C INFO and capabilities
│   │   ├── message.py
│   │   ├── smbus.py            SMBus API facade
│   │   └── validation.py
│   ├── spi/
│   │   ├── channel.py
│   │   ├── commands.py          Pure SPI clock, configuration and exchange codecs
│   │   ├── host_channel.py      SPI commands over session channels
│   │   ├── info.py              SPI INFO and capabilities
│   │   ├── spidev.py           spidev-style API facade
│   │   └── validation.py
│   ├── cli/                    CLI parsing and execution
│   ├── adapter/
│   │   ├── __init__.py         Full adapter imports
│   │   ├── facade.py           Adapter facade and lifetime
│   │   └── information.py      Identity and decoded status snapshots
│   ├── session/
│   │   ├── connection.py       Host session lifetime and channel access
│   │   ├── channels.py         Exchange admission and report dispatch
│   │   ├── tracking.py         Per-channel sequencing and recovery state
│   │   ├── lifetime.py         Per-handle admission and close
│   │   ├── requests.py         Request and delivery state
│   │   ├── native.py           Reserved bounded native-call workers
│   │   └── reset.py            Explicit reset evidence and outcomes
│   ├── backends/
│   │   ├── descriptor.py       HID report declaration validation
│   │   └── hidapi.py           HIDAPI selection and Feature report access
│   ├── codecs.py               Identity, framing and stream codecs
│   ├── errors.py               Public error types
│   └── py.typed                Type information marker
└── tests/
    ├── i2c/                    I²C facade and bus-codec tests
    ├── spi/                    SPI facade, INFO/transfer codec tests and fake channel
    ├── cli/                    CLI tests
    ├── adapter/                Full adapter lifecycle and status tests
    ├── session/                Session, reset and dispatch tests
    ├── backends/               HIDAPI integration tests
    ├── vectors/                Independent current-contract Identity, INFO and transfer vectors
    ├── fixtures.py             Shared report fixtures
    ├── test_codecs_*.py        Shared codecs.py tests
    └── test_imports.py          Public import tests
```

Test directories mirror the source packages. Test names start with the source
module name; cross-layer integration, distribution checks and shared vectors
remain at the test root. A source module may have multiple focused test files.

## Development

Python 3.10 or later is required. From this directory:

```sh
python3 -m pip install -e '.[hid,test,quality]' build
python3 -m pytest --cov=openhidbus --cov-fail-under=92
python3 -m ruff check src tests
python3 -m mypy
python3 -m build
```

`build`, `ruff` and `mypy` are development tools, not runtime dependencies.
The `hid` extra installs the `hidapi` binding. Pytest treats warnings as
errors, and `mypy` checks both `src/openhidbus` and the tests. Pull-request CI
runs the tests on Linux, Windows and macOS with Python 3.10 to 3.14 and both
both the oldest supported HIDAPI (0.15) and the latest release, and type-checks every platform. Configuration is not evidence of a successful CI run. A previous
discovery-only smoke check found a reference Pico 2 before the current
direct-access implementation. A later
Linux/Pico 2 check validated bus-enabled discovery after flashing, without
issuing bus Output. No peripheral I²C/SPI transaction was tested in that check.

To smoke-test an installed wheel or source distribution separately from the
source tree, install it into an empty target directory, then run:

```sh
PYTHONPATH=/path/to/target python3 tests/installed_smoke.py /path/to/target
```

The check verifies the imported package location, typing marker, codecs, and
fake-backed I²C and SPI CLI calls. The default pytest suite also builds both
distributions in temporary targets and exercises the installed library and
CLI with fake channels. These checks do not exercise HID or hardware. The test
extra includes the build tools.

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

`SMBus` accepts an already-open `I2cChannel`; it owns that channel and closes
it on context exit. It provides byte, word, SMBus process call and block write,
and fixed-length I²C block methods, plus raw `read`, `write`, and `write_read`
methods. `I2cMessage` (also exported as `i2c_msg`) and `i2c_rdwr` support
one read, one write, or one same-address write followed by a read. Register
reads are single combined transfers, and word data uses SMBus little-endian
order. When constructing `I2cMessage` directly, pass nonempty `bytes` of at
most 1012 bytes and a boolean `reading` flag; channel limits also apply.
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
[host guidance](../../docs/reference/openhidbus-host.md#i2c-sentinel-transfers).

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

The following entry points exist for API shape but raise
`UnsupportedOperationError` without bus activity:

* `open`, and `SMBus` construction with an integer or path selector: logical
  bus routing is not implemented. `SMBus()` creates an unbound instance;
  operations requiring a channel fail until routing exists.
* `enable_pec` and reading or setting `pec`.

The `i2c_msg` name aliases this project's `I2cMessage`; it does not provide
the upstream type's full interface. The facade does not provide the
`smbus2` import name, ten-bit addresses, or host-notify semantics. `force=True`
is unsupported. Fixed block lengths are limited to
1–32 bytes and to the channel's advertised limits.
`funcs` provides a conservative Linux-compatible SMBus functionality bitmask
derived from the supplied channel, not a Linux ioctl result. Block flags require
capacity for the full 32-byte API limit; smaller transfers can still work.
It does not advertise unrestricted I²C message lists, PEC or ten-bit addressing.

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

`SpiDev` owns an already-open `SpiChannel` and an explicit chip-select number.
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
This current `openhidbus.SpiDev` behavior is not a claim that `xfer` preserves
upstream `spidev` block-select behavior. The proposed
[compatibility profile](../api-profiles.md#python-spidev)
rejects `xfer` rather than claiming that equivalence.
Requests exceeding advertised limits are rejected, never split. Modes,
bit order, and the expected fixed chip-select polarity are checked against
capabilities. Only 8-bit words and zero explicitly requested delay are
supported; existing channel delays are retained. Current three-wire settings
cannot be used for a full-duplex exchange; that operation raises
`UnsupportedOperationError` before submission. Set `cshigh`
to `True` for an advertised active-high select. Unsupported settings such as
`no_cs`, `threewire`, `loop`, `read0`, and `mosi_idle_low` raise
`UnsupportedOperationError` on both read and assignment.

`max_speed_hz` sets the ceiling for subsequent operations; a nonzero
per-transfer speed overrides it for that exchange only. The property reads
the last committed rate after a successful exchange, or the requested
ceiling before one. `committed_speed_hz` is `None` until an exchange succeeds.
`SpiDev()` creates an unbound instance, and `open` and `open_path` are
placeholders that raise `UnsupportedOperationError` without touching an
injected channel. There is no logical routing or `spidev` import; this is a
similar API, not source compatibility with upstream.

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
  "history": "unverified",
  "i2c": {"0": {"rate_hz": 100000}},
  "spi": {"0": {"polarity_mask": 0, "external_selects": "none"}}
}
```

For example, `ohbp i2cdetect --config board.json --confirm-board -y 0` uses
the saved rate only after the user confirms the board matches its settings.
With multiple candidates, the command also requires `--device PATH`; the
saved path does not select an adapter. Command-line rates and history override
the file; device paths and SPI masks must agree. Saved board settings require
the device path in the file and `--confirm-board` whenever they are used.
A device path can change when the adapter re-enumerates after a reset, a
replug or a host restart; update the saved `device` value to the new path
after confirming the board.
`-y` does not confirm the board.

Bus commands open directly without a reset.

```sh
ohbp i2cdetect -y 0
ohbp i2cget --history unverified --i2c-rate-hz 100000 -y 0 0x50 0x10
ohbp i2cset --history unverified --i2c-rate-hz 100000 -y 0 0x50 0x10 0xab
ohbp i2ctransfer --history unverified --i2c-rate-hz 100000 -y 0 w1@0x50 0x10 r2
ohbp i2cdetect --history unverified --i2c-rate-hz 100000 -y 0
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
Bus commands default to unverified history without a per-command warning;
`--history unverified` remains available explicitly. Old
requests may still execute, and stale responses can be mistaken for current
results, even apparent success. Random initial sequence numbers reduce some
collisions but cannot prove synchronization. The CLI reports detected errors
without automatically retrying; users must coordinate access and decide whether
another operation or board-specific recovery is safe. For common bus failures,
the CLI reports relevant next steps; it does not automatically retry or reset.
The CLI exposes System Reset only as the confirmed `device reset` command and
does not expose channel reset; the library operations require the evidence
objects described below. The
[shared host policy](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance)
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
ohbp spidev_test --history unverified -y --channel 0 --cs 0 \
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
from openhidbus import SMBus
from openhidbus.i2c import open_i2c_channel
from openhidbus.adapter import open_adapter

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

## HIDAPI backend status

The backend is a thin HIDAPI wrapper: it uses only HIDAPI enumeration, open,
report-descriptor, Feature and interrupt report calls, and does not read sysfs
or reset USB. It selects one interface by its OHBP Usage Page and Usage. If
multiple matches exist, select one with `--device PATH`; selection does not use
VID/PID or enumeration order.
On Linux, the backend loads the `hidapi` package's `hidraw` module when it is
available, because HIDAPI's hidraw backend reports usage fields and leaves the
kernel HID driver attached. The package's `hid` module uses libusb, which
reports zero usage fields, so it finds no candidates on Linux.
Before enabling channel Output, the backend validates a conservative
byte-field report descriptor profile against Device Identity, reads advertised
channel INFO, and reads reset status last. USB interface, speed and endpoint
properties are not visible through HIDAPI, so the backend does not check them.
Windows and macOS retain discovery, information reads and System Reset;
direct bus access is admitted only on Linux, where it has been exercised.
Linux's admitted profile supports single-frame Output; fragmented requests are
rejected before submission until Output ordering and delivery evidence exists
for the backend. Windows HIDAPI reconstructs a report descriptor that the same
profile check validates before a System Reset write; channel Output remains
blocked on Windows and macOS independently of report-layout parsing. In addition to fake-backed
tests, one Linux/Pico 2 discovery
check exercised the corrected descriptor; it did not test bus transactions.
If report declarations do not match Device Identity, the error identifies the
first mismatched report. Install firmware whose HID descriptor conforms to the
current protocol before retrying; INFO status alone does not establish that the
descriptor is valid.
The adapter layer exposes the INFO reads as an `AdapterStatus` snapshot;
they are not atomic. An observed change to a channel's session-fixed
capabilities or limits invalidates channel use and requires rediscovery.
Unexpected changes to readiness, clock or SPI settings invalidate cached
preparation; a later requested operation checks INFO and prepares again when
safe to do so.
Default `open_adapter()` provides read-only discovery.
`unverified_bus_io=True` enables channel access without proof of prior session
history; the caller accepts the stale traffic risks above. The CLI uses this
mode.
Any `hidapi` release from 0.15 onwards is supported; there is no version gate
or upper bound. 0.15 is the floor because it is the first release that exposes
`get_report_descriptor`, which the report-declaration check requires; an older
binding fails that check before any Output. One child process owns the main
HID handle and serializes native calls. At open, a second child process tries
to open the same path as a separate diagnostic handle. If the OS or binding
refuses that second open, the host closes it and falls back to the main
handle: a diagnostic that finds the process owner busy fails fast as
explicitly not attempted, and its reason is preserved with the original
operation error. Open, close,
Output, Input and Feature calls can
therefore block without holding the host interpreter's runtime lock. Reserved
Output, Input, management and diagnostic caller workers provide independent
waits; an occupied role rejects later work rather than queueing it, and a late
call retains the process owner and applicable channel quarantine. Terminating
an owner on shutdown does not cancel a USB operation or prove that earlier
Output did not execute. The generic
adapter serializes access to the shared HID stream; bus wrappers read INFO
after errors and check clock/configuration results with fresh INFO.
Session close rejects new I/O and waits
for already-entered native calls before closing the HID handle, so close can
also wait indefinitely. A native caller may use
`adapter.close(native_wait_timeout=seconds)` to bound the wait for active
native I/O and a concurrent close. A requested zero wait gets one explicit
10 ms cleanup-grace turn so an already-idle backend can finish close without
turning scheduler latency into an idle-session failure. If the bounded wait
expires while waiting for active I/O,
`TimeoutError` is raised, the adapter rejects new I/O, and the handle remains
open until a later explicit `close()` after the calls finish. If another close
is in progress, timeout does not cancel it; wait for its result before reusing
the interface. Do not reopen or use the interface while old I/O remains active;
its completion may be unknown. This option does not cancel I/O. Backend close
runs after all reserved native calls return and may itself be bounded by the
caller's close wait. A context manager's automatic close has no timeout. A response observed or committed at or
after its channel's total-wait limit is reported as completion unknown. Bus
access also requires a working suspend-inclusive monotonic clock: Linux
`CLOCK_BOOTTIME`, macOS `CLOCK_MONOTONIC_RAW`, or Windows
`QueryPerformanceCounter` as identified by Python's performance counter. Access is
refused if the required clock is unavailable. Package and mock checks do not
establish native HID or bus compatibility on any platform.

If a caller is interrupted or cancelled after Output starts, the current implementation
continues waiting in that call until the response resolves or the original
total-wait limit expires. A committed result is retained on the interruption
as `request_result`; a reconciliation failure is available as
`completion_error`. If the interruption occurs before submitting the current
request, `request_not_submitted` is true. An unresolved write remains blocked, and an unattributed
provisional response is not presented as a completed result. The native call
may still complete later, but its worker stays quarantined. An interruption during reconciliation of a
failed Output retains that original failure as `write_error`.
If the deadline clock fails before any Output begins, the exception reports
`request_not_submitted` and the caller may try a new operation after the clock
is working again, unless another failure independently blocks the channel.

After an uncertain Output failure, the session stops sending fragments and
continues reading through the original limit unless the session fails first.
It preserves the write failure and any unattributed response, blocks that
channel and does not automatically retry.

For native callers, `open_adapter(total_wait_allowance_ms=...)` sets the
additional total-wait budget beyond the channel's advertised `operation_ms`.
The default is 31,000 ms; accepted values are 1,001 through 4,294,967,295 ms.
This budget includes an unmeasured USB-delivery allowance and suspended time,
and does not guarantee that a response will arrive within it. Choose a value
that accommodates the backend, other channels and expected suspend periods.
The CLI uses the default.

Linux bus access requires permission to open the selected HID interface for
read/write. This project does not ship a udev rule; configure a narrow,
administrator-managed device policy for the selected adapter rather than
making device nodes world-writable. OS permissions or exclusive opens can help
where supported, but the library does not guarantee that they prevent other HID
clients from accessing the adapter. The user must ensure exclusive access.
See the [OHBP USB session rules](../../docs/reference/openhidbus-protocol.md#usb-sessions)
and [host reference](../../docs/reference/openhidbus-host.md).

## Channel implementation obligations

`I2cChannel` is an API boundary, not a USB implementation or a conformance
guarantee. A channel implementation must validate Device Identity, descriptor
and INFO reports, enforce channel state and clock,
correlate responses, preserve partial progress, and handle finite deadlines as
specified by the host reference. It must serialize operations through its
opened adapter session. It does not coordinate external HID clients or enforce
exclusive ownership of the interface; the user must prevent competing access.
It must implement `invalidate()` so all users of a failed channel observe the
failure and complete the required status and pending INFO checks before a
caller-directed operation. INFO does not establish synchronization: earlier
work or responses may remain. A clean boundary requires a new session and
exclusion of old host-buffered traffic. The caller may instead explicitly
accept the uncertainty described in the host reference. It must
implement `transfer_counted()` and `probe_read()` according to the
sentinel forms when advertising those capabilities, return validated
`I2cTransferResult` values, raise the appropriate errors, and never retry a
potentially executed operation. The CLI does not load caller-supplied modules
or factories; these interfaces are used by the library facades and test fakes.

`SpiChannel` has the same request-serialization and recovery obligations. Its
`exchange` must serialize clock preparation and exchange against other users
through the adapter session, validate any clock response and its required INFO
check before bus activity, and preserve a single chip-select interval. It
returns `SpiExchangeResult` with the accepted clock and received bytes under
the chosen history policy. It performs read-only exchanges with zero fill and
full-duplex exchanges when both directions are nonempty.

The following requirements define the integration contract for channel
implementations used by the library:

| Area | Channel implementation requirement |
| --- | --- |
| Selection and session | Validate the one OHBP interface, Device Identity, descriptor and coherent channel INFO before I/O. Reject ambiguous device selection. Serialize operations through this adapter session; external hardware coordination belongs to the caller. |
| Report/session handling | Derive report IDs from validated identity counts, normalize backend report-ID conventions, validate canonical 64-byte reports, and keep request, sequence and failure state per channel report ID. Allow only one outstanding request per channel; demultiplex the shared Input stream and correlate channel, sequence, command and target. |
| Preparation and deadlines | Track outstanding requests, enforce channel readiness, validate clock responses, and confirm required INFO. Document when stale traffic cannot be excluded; INFO and caller authorization do not prove synchronization. Transport applies the supplied finite deadline subject to backend limitations. |
| I²C operations | Preserve each submitted transfer as one bus transaction, including combined write-read boundaries. Check advertised limits and operation capabilities before submission. Only expose counted reads or read-direction probes when the implementation supports the corresponding sentinel form. |
| SPI operations | Apply the requested speed as a clock ceiling, confirm the committed clock, and preserve one select interval per exchange. Keep byte order, mode, polarity and duplex semantics exact; do not split or approximate a transfer. |
| Failure and recovery | Preserve peer status and reliable partial progress. Treat transport failure or lost/invalid response as potentially unknown completion, invalidate the affected channel, and never retry automatically. Do not implicitly reset a channel or adapter. |

Clock control and session preparation belong to the channel implementation:
the native I²C and SPI channels expose `set_clock()`, and
`SpiChannel.exchange()` applies an explicitly requested SPI clock ceiling.
`ChannelResetAuthorization` makes channel reset explicit. It requires
caller-supplied synchronized-history and board-safety evidence plus the known
clock history needed to verify post-reset state. `HidAdapter.request_system_reset`
requires explicit board-wide safety and prior-reset exclusion evidence, fences
channel Output and writes report `0x02` once. `wait_for_system_reset()` closes
the old session, waits within a caller-supplied bound (following a changed
path only when exactly one candidate is present), re-identifies the
returning adapter and performs fresh read-only discovery. A completed Feature
write confirms acceptance only; the recovery method does not report success
until the returning adapter's `Ready` status and identity fields match the
authorized reset candidate with a new session ID. Device Identity has no serial
number, so this confirms a compatible adapter, not the same physical unit; keep
other identical adapters detached during recovery. Discovery failures,
including a session change during discovery, are retried until the bound
expires. The host does not issue a USB reset; the firmware
reset itself makes the adapter re-enumerate.

If INFO observes an inhibited channel or a reset in progress, ordinary bus work
stays blocked. A synchronized, authorized reset can recover the channel and
clears that restriction only after its required INFO check passes. Reopening
with unverified history does not prove that earlier traffic is absent. A valid
`INTERNAL` or `CONTROLLER_INHIBITED` response also blocks further requests until
that caller-directed recovery succeeds.
The native SPI exchange accepts `SpiSettings` and applies complete replacement
settings when needed, verifying the response and INFO. External selection is
available only through a caller-supplied `SpiExternalSelectCoordinator`. The
coordinator receives first-edge preparation, the actual attributed outcome,
and typed exchange-abort, reset, session-change and session-close events. It
must not block the Input path or re-enter the owning session. The CLI still
requires a no-external-selects declaration.

Channel implementations can use `DeviceIdentity.from_report`, `I2cInfo.from_report`,
`SpiInfo.from_report`, `openhidbus.i2c.I2cTransfer`,
`openhidbus.spi.SpiExchange`,
and `openhidbus.codecs` for implemented protocol byte handling.
These codecs do not establish descriptor validity, a clean session, clock
state, or safe response delivery, nor reserve the adapter from external users.
A response reassembly or correlation failure must invalidate the affected
channel, and raw error statuses still require the recovery described in the
host reference.

An `I2cChannel` implementation exposes `transfer_counted()` and `probe_read()` as
part of its typed interface. It must not advertise either capability unless
it implements the corresponding protocol operation. Unsupported operations must
raise `UnsupportedOperationError` rather than emulate a different transaction.

Tests use fakes; they do not establish HID, OS, firmware, hardware, or full protocol
conformance. The focused
[transfer vectors](tests/vectors/) exercise exact
I²C/SPI request and response bytes, including malformed correlation, status,
length and progress cases; they are vector-level codec evidence only. The
repository's historical shared corpus targets an earlier design and
is not conformance evidence for the current protocol.

## License

Copyright 2026 Ji Dong.

Licensed under [Apache-2.0](LICENSE).
