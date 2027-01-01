# OpenHIDBus Python host development

This guide gets you from a fresh checkout to a tested change. The
[README](README.md) is the user guide; the [reference](#reference) at the end
of this guide covers the native API and internal behavior in detail.

## Get started

Python 3.10 or later is required. From this directory:

```sh
python3 -m pip install -e '.[test,quality]'
python3 -m pytest --cov=openhidbus --cov-fail-under=92
python3 -m ruff check src tests
python3 -m ruff format --check src tests
python3 -m mypy
python3 -m build
```

These are the checks CI runs. Pytest treats warnings as errors, mypy is
strict for `src`, and Ruff limits McCabe complexity to 12. `build`, `ruff` and
`mypy` are development tools, not runtime dependencies; `hidapi` is a runtime
dependency.

Run the CLI from the source tree with:

```sh
PYTHONPATH=src python3 -m openhidbus.cli device list
```

Before changing behavior, read the governing documents:

* [Protocol](../../docs/reference/openhidbus-protocol.md): the wire contract.
* [Host reference](../../docs/reference/openhidbus-host.md): generic host
  rules for framing, deadlines and recovery.
* [Shared host architecture](../../docs/design/host-architecture.md): host
  responsibilities and the recovery policy shared by all host libraries.

## Code layout

```text
src/openhidbus/
  __init__.py     public API exports and __version__
  errors.py       exception types and channel-operation error handling
  cli/            the ohbp command (arguments, commands, reporting, config file)
  i2c/            SMBus facade, message objects and wrapper argument validation
  spi/            SpiDev facade and wrapper argument validation
  ohbp/           get_adapter(), Adapter, acquisition and private protocol engines
    handle.py     operation surface, transport binding, adapter status and reset submission
    _discovery.py acquisition, interface selection, validation and transport opening
    _adapter.py   pure Device Identity/System Reset decoding, statistics and reset models
    _frame.py     private HID report fragmentation, normalization and reassembly
    _stream.py    private message headers and I²C/SPI command/response codecs
    _transport.py private HID connection, native waits, Input dispatch and transaction state
    i2c_*.py      I²C INFO, channel interface/execution and address modes
    spi_*.py      SPI INFO, channel interface/execution and select contract
  hid_transport/  leaf wrapper for the Python HIDAPI binding
tests/            mirrors src/; integration/ holds real-HIDAPI and hardware tests
```

OHBP owns the protocol-facing bus modules:

| File | Contents |
| --- | --- |
| `i2c_channel.py`, `spi_channel.py` | Consolidated interfaces, result/settings models, stateless transactions, explicit controls and select safety |
| `i2c_info.py`, `spi_info.py` | INFO decoding and capability models |
| `_frame.py` | Private HID report framing; no bus commands or message-header codec |
| `_stream.py` | Private message-header and I²C/SPI request/response codecs; no HID I/O |
| `i2c_address.py` | Explicit address modes and shared address checks |

The `i2c/` and `spi/` packages retain the SMBus/SpiDev wrappers and their
argument/return conventions. They import from `openhidbus.ohbp`, call public
adapter operations and consume decoded models;
they do not parse Feature reports or encode channel commands.

Test files are named after the source module they cover; a module may have
several focused test files. Shared codec, vector, distribution, import and
version tests, `fixtures.py` and `installed_smoke.py` stay at the test root.
Current-contract vectors are in `tests/vectors/`.

## How it works

```text
CLI -> SMBus / SpiDev -> Adapter -> typed channels -> private transport -> HID binding
        (i2c/, spi/)       (ohbp/handle.py)          (ohbp/_transport.py) (hid_transport/)
                                  |
                        adapter selection / authorized reset
                         (ohbp/ private implementation)
```

* **Layering.** The CLI, wrappers, error annotations and root exports import
  OHBP APIs only from `ohbp/__init__.py`. It exposes `Adapter`, acquisition
  helpers and supported model/interface types, with ordinary typed imports
  and lazy acquisition calls. Consumers never obtain private channel engines.
  Backend/framing plumbing and white-box tests may import internal wire helpers;
  structural tests enforce this boundary for application consumers.
  Models are implemented in their named modules; raw reports, channel engines and
  descriptor/reassembly plumbing are not public handle operations.
  `ohbp/_adapter.py` owns pure adapter Feature decoding and reset models;
  it has no backend, transaction or hardware-owner implementation.
  Device Identity supplies expected descriptor declarations. Bus INFO/command
  codecs live in OHBP and stay pure. Native OHBP channels own fresh INFO validation,
  explicit control confirmation and transaction execution over one shared
  backend context. They have no mutable INFO, prepared-clock or configuration
  cache; immutable capability bindings and SPI select ownership remain.
  The entry-point factory lazily delegates acquisition to `ohbp/_discovery.py`;
  codecs and the handle do not import acquisition execution.
  One concrete `Adapter` in `ohbp/handle.py` supplies backend I/O and
  adapter-wide reset policy. Wrapper packages preserve
  the SMBus/SpiDev calling and transaction conventions.
* **Adapter I/O.** `get_adapter()` returns an `Adapter` or `None`.
  `send(channel, cmd, write, read_length, target=...)` returns read bytes on
  success and raises `DeviceError` for a valid non-success peer status, retaining
  status, write progress and partial read bytes. Transport failures remain
  exceptions rather than synthetic device statuses. I²C transfer (`0x20`) and
  SPI exchange (`0x40`) dispatch to the existing typed channel path; sequences
  remain internally allocated and no operation is automatically retried.
  Targets are protocol-encoded; I²C count-prefixed reads use `read_length=0xffff`,
  and `read_probe=True` selects its explicit read-direction probe.
  Optional clock/settings expectations never change configuration.
  `send` cannot submit clock, configuration or reset commands.
  SMBus uses the bytes interface for adapter-backed operations. SpiDev retains
  `spi_transfer` to obtain the committed clock captured under the operation
  gate; a later INFO read cannot safely substitute for that receipt.
  Its `get_device_info`, `get_i2c_info` and `get_spi_info` return decoded,
  fresh information. Channel INFO includes named statistics; identity belongs
  directly to the adapter and is refreshed by `get_device_info`. Its `name`
  derives from reported board/MCU metadata, with a selector fallback.
  Changed session/layout observations fence the old
  backend instead of replacing it. I²C read/write/write-read and SPI operations
  reuse private engines retained by the handle. Per-channel creation locks
  prevent duplicate engines, not concurrent work on different channels.
  `i2c_setup` binds channel limits without configuring the device.
  Wrappers query public INFO for capabilities and fence malformed results through
  `i2c_invalidate`/`spi_invalidate`, never by resetting or accessing an engine.
  Before SPI work, `spi_setup` binds board polarity and external-select safety;
  it cannot replace that binding. An omitted coordinator on later setup retains
  the original coordinator. `device_reset` directly owns authorization/submission.
  There is no embedded reset recovery framework;
  re-identification and restart confirmation are explicit caller workflows.
  Acceptance is not restart confirmation.
  Board-specific safety remains caller supplied.
  Discovery constructs `Adapter` with one validated backend. There is no
  abstract adapter base or second concrete adapter class. Wire decoding remains
  pure in `_adapter.py`; report `0x01` metadata and report `0x02` reset operations
  belong to the adapter.
  The opened adapter owns one connection and its channel contexts.
  All bus operations use typed command codecs: validate the request, check
  fresh INFO under the channel gate, submit once and decode the correlated
  result. The public bytes interface does not add a parallel raw-stream engine
  or raw request wrapper.
  Clock, configuration and reset use their explicit typed controls.
  OHBP native channels use private shared-channel execution for their typed
  command parsing, INFO verification and authorized reset preparation; none of
  that machinery is a public handle operation.
  `_frame.py` and `_stream.py` are the two private wire-codec layers. Their
  declarations are not re-exported as public wire-command constructors.
  The former `codec.py`, `i2c_commands.py` and `spi_commands.py` modules are
  removed without aliases; white-box/vector tests import the private modules.
* **Direct execution.** `Adapter` uses one private `HidTransport` for Feature I/O,
  channel access, session invalidation and reset admission. There is no separate
  `adapter/` package, forwarding shim or backend/channel contract layer.
  The top-level `backend.py`, `_channels.py` and `_hid_io.py` modules are removed
  without aliases. Their required machinery is consolidated in
  [`ohbp/_transport.py`](src/openhidbus/ohbp/_transport.py): the HID connection,
  bounded native waits and late cleanup,
  shared Input dispatch and per-channel request correlation. This is a module
  consolidation, not removal of deadlines or uncertainty safeguards.
  There is no separate request-tracker object or second channel map.
  Channel limits come from active channel handles, not duplicated records.
  `ohbp/_discovery.py` owns selection and opening; `ohbp/handle.py` owns reset
  authorization and outcomes, while the transport fences shared I/O during
  submission. OHBP I²C/SPI channels apply typed request validation,
  fresh INFO validation and explicit controls. The private transport retains sequence
  state, pending INFO verifiers, uncertainty fences and monotonic evidence that
  a clock was set this session, not mutable bus settings.
  Board-specific select callbacks remain
  caller supplied; their orchestration and completion safeguards are in the
  OHBP SPI channel, not in the wire codecs.
  The sibling `hid_transport/` facade exposes generic interface
  records, `HidFilter`, `search_interfaces()` and `open_interface()`; it does not
  import from other OpenHIDBus packages or know OHBP identifiers. Binding loading and
  device creation are internal plumbing.
* **Opening.** Discovery selects the one interface with the OHBP Usage Page
  and Usage, validates the report descriptor against Device Identity, reads
  identity and reset status without scanning channel INFO. OHBP's decoded
  identity derives report IDs and expected descriptor declarations.
  Adapter status contains only the opened identity and fresh reset status.
  Channel INFO is decoded on demand by OHBP. There is no adapter-wide
  INFO cache, capability-baseline map, unavailable-channel set or `refresh()`
  scan. Active OHBP channels reuse their existing state for current INFO.
  A shared channel invokes its OHBP-owned INFO observer on normal Feature reads,
  preserving invalidation and session-change checks without a second cache.
  With no selector, `get_adapter()` opens the first candidate; an exact selector
  matches only that path. No match returns `None`; failures raise without
  skipping a failed candidate or retrying failed session validation.
  `_discovery.py` retains one live adapter per hardware selector in a
  process-local registry. Repeated default acquisition reuses its first selected
  adapter; explicit acquisition reuses the matching object. Per-device creation
  locks prevent duplicate opens without blocking opens of other devices.
  A closed adapter is replaced on the next acquisition; failures and reset
  fences do not implicitly close or replace a live object. Reuse does not read
  Feature reports or prove connectivity. Explicit mode/wait-policy conflicts
  are rejected instead of reconfiguring a shared backend.
  Enumeration order is unstable. The adapter-control `open_adapter()` used
  by the CLI retains its single-candidate rule; its `bus_io=True` is not a
  safety override. Public acquisition automatically enables channel access
  only when the backend proves both Output/Input initiation ordering and a
  clean traffic boundary. Otherwise information remains available and channel
  operations raise. The last-sent sequence is transient to the active channel
  context and is not transferred between owners. The bundled backend proves
  neither. A shared 10-second deadline covers binding import, enumeration,
  selection and opening. On timeout, `HidDiscoveryTimeout`
  exposes a non-cancellable `completion` future for retained late work and
  cleanup. Acquisition uses the existing bounded worker mechanism; up to four
  operations may remain outstanding. All opened-handle acquisition uses one
  enumeration, one deadline and one validation attempt. Failed opens retain
  their handles until cleanup completes.
* **Requests.** Each channel allows one outstanding request and serializes its
  clock, configuration and bus operations. Different channels can have
  requests in flight at once; one HID reader routes Input reports to the
  matching channel and sequence. Report IDs come from the validated identity.
  The HIDAPI backend accepts only requests that fit in one 64-byte Output
  report; fragmented Output is rejected before request preparation. Input
  responses may still span several reports.
* **Native calls.** The host imports the HIDAPI binding (`hidraw` on Linux,
  otherwise `hid`) and calls it in-process. Calls run on reserved workers with
  bounded caller waits; a timeout does not cancel native work, and the handle
  remains retained until that work finishes. Calls on one device are
  serialized, and a diagnostic read is rejected as not attempted if the
  device is already busy. There is no process-level containment: a binding
  that holds the GIL or crashes during import or teardown can stall or crash
  the host. The supported OS/binding combinations still need validation for
  those risks.
* **Wrapper ownership.** `SMBus` and `SpiDev` borrow the factory adapter or a
  supplied `adapter=`. Closing or collecting a wrapper does not close shared
  hardware. Explicit adapter close/context exit closes it for every borrower.
  Standalone supplied channel objects remain wrapper-owned. There are no
  reference counts, leases or automatic last-wrapper close.

### Generic HID transport API

The private `hid_transport` package wraps the external HIDAPI binding and owns
generic discovery and native handle lifetime:

Its supported surface is `HidFilter`, `HidInterface`, `HidHandle`,
`search_interfaces`, `open_interface`, `HidApiBindingError` and
`HidApiEnumerationError`. Native binding/device protocols and setup helpers
are private backend plumbing, not caller APIs.

```python
from openhidbus.hid_transport import HidFilter, open_interface, search_interfaces

interfaces = search_interfaces(HidFilter(vendor_id=0x1209))
if interfaces:
    device = open_interface(interfaces[0])
    try:
        descriptor = device.get_report_descriptor()
    finally:
        device.close()
```

`HidFilter` accepts exact selector, vendor/product ID and Usage Page/Usage
criteria; `None` leaves a field unrestricted. Search does not create or open
handles, and its results do not prove any protocol identity. `open_interface()`
returns the module-owned `HidHandle`, not the external binding's device. Its
`read`, `get_feature_report` and `get_report_descriptor` return `bytes`;
`write` and `send_feature_report` return the native count unchanged, including
short or negative results. `close` delegates to the native handle. Native
exceptions propagate unchanged and no call is retried. A failed
open closes the created handle; a cleanup failure is chained to the original
error. These calls are synchronous and provide no bounded-wait guarantee.
Callers do not need `load_binding` or `create_device`. Adapter discovery keeps
its separately controlled binding/create/open stages inside its bounded
workers so late handles and cleanup remain tracked.

**Concurrency and closing are caller responsibilities.** The thin wrapper
does not add locks or a closed-state tracker. Serialize all operations on one
handle, including reads, writes, Feature operations and closing. Stop admitting
new operations and wait for any in-flight call to finish before closing; do
not use concurrent close to interrupt a blocking read. Use a finite read timeout
when the binding supports it, but this does not guarantee a bounded caller wait
or cancellation of native work.

Do not assume repeated `close()` is safe or idempotent. Arrange one close attempt,
normally in `finally`, and do not reuse the handle afterward. If close raises,
the native resource state is unknown; the wrapper does not hide the failure,
retry cleanup or guarantee release. These rules apply to direct `HidHandle`
use; the opened backend separately manages serialization and bounded cleanup.

Use `get_adapter()` for OHBP access: it applies OHBP selection and validates
Device Identity and report layout. Raw HID access is not an alternative way
to bypass the host's channel-output safety policy.

## Rules for changes

* Never split, retry or replay an operation that may have executed, and never
  reset implicitly.
* Preserve each I²C transaction and each SPI chip-select interval exactly.
* Check advertised capabilities and limits before sending; raise
  `UnsupportedOperationError` instead of emulating a different operation.
* Treat a lost, late or malformed response as unknown completion: invalidate
  the channel and keep any reliable partial progress.
* Do not log bus payloads or target addresses.
* Keep the `SMBus` and `SpiDev` facades consistent with the `smbus2` and
  `spidev` APIs, and document any difference in the README and
  [API profiles](../api-profiles.md).
* Add focused tests for new behavior and update the README for user-visible
  changes.

## Testing

### Distribution checks

The default pytest run builds both distributions in temporary targets and
runs the installed library and CLI with fake channels. To check a built
distribution as a user would install it:

```sh
python3 -m build --outdir /tmp/ohbp-dist
python3 ../../tools/validation/install-python-dist.py wheel /tmp/ohbp-dist /tmp/ohbp-venv
/tmp/ohbp-venv/bin/python tests/installed_smoke.py /tmp/ohbp-venv
```

`install-python-dist.py` creates a fresh virtual environment, installs the
wheel or sdist with its runtime dependencies, runs `pip check` and confirms that the
installed version matches the built one and came from git. The smoke check
verifies the package location, typing marker, HID binding availability, codecs
and fake-backed CLI calls. None of these checks exercises HID or hardware.

The version comes from the `vX.Y.Z` release tag through hatch-vcs; untagged
builds get a development version. `openhidbus.__version__` reads the installed
metadata and falls back to `0.0.0.dev0` when the package is not installed.

### Continuous integration

The Python checks run in **PR Check** (pull requests to `main` and manual
runs for other branches) and again in **Release**. The
[GitHub Actions guide](../../docs/tests/github-actions.md) describes the
workflows. One matrix job in
[`host-validation.yml`](../../.github/workflows/host-validation.yml) runs the
Python steps for every entry. It tests Python 3.14 on Ubuntu, Windows and
macOS, where the same job also runs the .NET and Rust checks. One Ubuntu job,
for Python only, tests the oldest supported Python, 3.10, and pins
`hidapi==0.15.*`, the oldest supported binding, in every environment it
creates. Python 3.11 to 3.13 are not run in
CI. Every Python job:

1. runs the tests with the coverage minimum, including
   `tests/integration/test_hidapi_runtime.py`, which loads the real binding
   in-process and enumerates devices;
2. builds the wheel and sdist and installs each into a fresh environment with
   the latest `hidapi` from PyPI (or the pinned one);
3. runs `ohbp --version`, the help of every command and invalid commands that
   must fail before opening an adapter;
4. runs the installed smoke check;
5. runs `ohbp device list` and `ohbp device info` through the real backend;
   without an adapter, `device info` must report that none was found.

The Ubuntu / Python 3.14 job also runs Ruff and mypy with `--platform`
`linux`, `win32` and `darwin` and `--python-version` `3.10` and `3.14`.
Hosted runners have no adapter, so CI is regression evidence, not hardware
evidence.

### Hardware tests

Hardware tests are opt-in and need one exclusively selected adapter. The
read-only check opens the adapter, validates its descriptor and reads its
information. It also closes and reopens the selected path to verify that one
session can be recreated without bus I/O:

```sh
OPENHIDBUS_HID_PATH=/dev/hidrawN python3 -m pytest tests/integration/test_hidapi_native.py
```

Setting `OPENHIDBUS_CONFIRM_CLOCK_CHANGE=1`, `OPENHIDBUS_I2C_CHANNEL=0` and
`OPENHIDBUS_I2C_RATE_HZ=100000` also runs a case that changes that channel's
clock and checks one full Output, Input and INFO cycle without a bus
transaction.

Bus activity is separately guarded because a transfer can change peripheral
state. Prepare a fixture with known command, response and safe board wiring,
then set every value shown here:

```sh
export OPENHIDBUS_HID_PATH=/dev/hidrawN
export OPENHIDBUS_CONFIRM_I2C_TRANSFER=1
export OPENHIDBUS_I2C_CHANNEL=0
export OPENHIDBUS_I2C_ADDRESS=0x50
export OPENHIDBUS_I2C_RATE_HZ=100000
export OPENHIDBUS_I2C_WRITE_HEX=00
export OPENHIDBUS_I2C_READ_LENGTH=1
export OPENHIDBUS_I2C_EXPECTED_HEX=ab
python3 -m pytest tests/integration/test_hidapi_native.py -k confirmed_i2c_transfer
```

For a full-duplex SPI fixture, provide the trusted board-wide polarity mask
and known exchange response. The mask bit for the selected chip select must
match physical wiring:

```sh
export OPENHIDBUS_CONFIRM_SPI_TRANSFER=1
export OPENHIDBUS_SPI_CHANNEL=0
export OPENHIDBUS_SPI_CS=0
export OPENHIDBUS_SPI_POLARITY_MASK=0
export OPENHIDBUS_SPI_SPEED_HZ=1000000
export OPENHIDBUS_SPI_WRITE_HEX="9f 00 00 00"
export OPENHIDBUS_SPI_EXPECTED_HEX="ef 40 18 00"
python3 -m pytest tests/integration/test_hidapi_native.py -k confirmed_spi_exchange
```

Channel recovery is opt-in independently for each bus:

```sh
export OPENHIDBUS_CONFIRM_I2C_RESET=1
export OPENHIDBUS_I2C_CHANNEL=0
export OPENHIDBUS_I2C_RATE_HZ=100000
python3 -m pytest tests/integration/test_hidapi_native.py -k confirmed_channel_reset

export OPENHIDBUS_CONFIRM_SPI_RESET=1
export OPENHIDBUS_SPI_CHANNEL=0
export OPENHIDBUS_SPI_POLARITY_MASK=0
export OPENHIDBUS_SPI_SPEED_HZ=1000000
python3 -m pytest tests/integration/test_hidapi_native.py -k confirmed_channel_reset
```

A System Reset interrupts every channel and can change the OS device path.
Run it only while all attached peripherals tolerate a board-wide reset and no
other program owns the adapter:

```sh
export OPENHIDBUS_CONFIRM_SYSTEM_RESET=1
python3 -m pytest tests/integration/test_hidapi_native.py -k authorized_system_reset
```

Run the same selected scenarios on Linux, Windows and macOS. A self-hosted
hardware CI job should set `OPENHIDBUS_HID_PATH` from an exclusively attached
fixture and should upload the resulting test record. Hosted GitHub runners
must continue to run only the read-only, no-adapter checks. Record hardware
runs in
[docs/tests/records](../../docs/tests/records/README.md).

### Evidence gaps

- CI loads the real HIDAPI binding on Linux, Windows and macOS, but hosted
  runners have no adapter. Test definitions now cover read-only reopen, known
  I²C/SPI exchanges, channel reset, System Reset and reconnect when explicitly
  enabled on a prepared fixture. No resulting cross-platform evidence is
  committed yet.
- No repository hardware run has established multi-report Output, report
  loss, suspend, timing, competing-client or external-select conformance.
  Python does not currently claim multi-report Output support.
- Passing an opt-in test is evidence only for the recorded fixture, firmware,
  backend and operating system.
- Visible HID device nodes or successful native enumeration do not establish
  an exclusive, prepared OHBP fixture. Hardware validation requires an
  explicitly selected adapter; do not automatically open an enumerated device
  or enable transfer/reset confirmations to fill an evidence gap.
- Unit tests use fakes. The [transfer vectors](tests/vectors) check exact I²C
  and SPI request and response bytes, including malformed correlation,
  status, length and progress cases, but only at codec level. The
  repository's historical shared corpus targets an earlier design and is not
  evidence for the current protocol.

## Reference

This section is for users of the native API and for maintainers. Everything
here builds on the README's [Safety](README.md#safety) rules.

### Handle I²C operations

Acquire one handle with `get_adapter()` and pass the channel number to its
operations. The bundled backend currently refuses channel Output because it
cannot prove the required safety guarantees.

* `i2c_read` and `i2c_write_read` return bytes; `i2c_write` returns the
  confirmed write count. `i2c_transfer` returns `I2cTransferResult` with counts
  and data. Write-read is one combined transaction with a repeated START.
  Empty transactions are rejected; address probes are explicit `i2c_probe`
  calls, optionally with `read_direction=True`.
* `i2c_transfer_counted` performs one count-prefixed transfer and returns
  Count with the data, within the advertised capacity.
* Transfer, counted-read and probe calls accept a per-call `rate_hz`. A handle
  without a rate uses the channel's current validated clock. The SMBus
  extension `rate_hz=` captures a requested rate for each operation.
  A matching rate on a ready channel does not trigger another clock command;
  a standalone clock setter still sends and confirms its explicit command.
  Native I²C execution uses `Adapter` directly and one shared-channel
  binding path for typed and raw operations. Current INFO is authoritative;
  there is no separate clock-confirmed flag. Unknown clock outcomes and the
  snapshot needed to check a failed clock remain because they prevent unsafe
  reuse. Capability/session validation and post-clock/reset INFO checks are
  shared, not duplicated. SMBus uses the public `i2c_transfer` operation for
  all ordinary handle-backed transfer shapes.
* `I2cAddress.seven_bit(0x50)` and `I2cAddress.ten_bit(0x50)` select the
  address mode; plain integers are seven-bit. Ten-bit operations need
  advertised support; read-direction probes and the facade are seven-bit only.
* A read-direction probe can leave a target holding SDA low and block the bus, even if
  INFO reports ready. An ACK does not identify a device, and an error does not
  prove that none is present. If `BUS_BUSY` persists, stop probing and use a
  board-specific recovery; an adapter or USB reset may not free the bus. See
  the [host guidance](../../docs/reference/openhidbus-host.md#i2c-sentinel-transfers).

### Handle SPI operations

* `spi_setup(channel, expected_cs_high, ...)` binds the trusted board-wide
  polarity mask and either no external selects or a supplied coordinator.
  Transfer methods require this setup; they do not infer physical safety.
* `spi_transfer()` is full duplex by default. `half_duplex=True` writes, then
  reads, within one select interval; `fill` sets the byte sent while reading.
  It returns `SpiExchangeResult` with received bytes and committed clock.
  `spi_read` returns bytes; `spi_write` returns nothing after confirmed success.
* `SpiSettings` can request three-wire mode and supported delays for one
  exchange. Its polarity mask must match the board declaration given when the
  channel was opened, and a three-wire exchange with both directions must be
  half duplex. The caller must know the board's wiring is suitable.
* Without `SpiSettings`, the current configuration is kept. If its polarity
  conflicts with the board declaration or external selection is enabled, the
  exchange fails instead of changing it.
* External selects need a caller-supplied `SpiExternalSelectCoordinator`. It
  receives the selected line, active polarity and requested SPI mode before
  Output. Preparation must establish that other selects are inactive and the
  intended select is ready before the first data edge. `finish_exchange()`
  receives verified or unverified response attribution and completion status;
  verified means the response was correlated, not that physical clocks have
  stopped. For uncertain or `INTERNAL` outcomes, use board-specific recovery
  rather than assume immediate deassertion is safe. A successful return means
  inactive/disarmed state and no pending reassertion are confirmed. The callback
  runs in retained background cleanup: the bus result is returned without
  waiting for it, and later SPI work is refused while cleanup is pending or
  failed. `get_spi_cleanup(channel)` exposes the retained cleanup future,
  including after handle close. Session lifecycle notifications may overlap
  cleanup; the coordinator must synchronize physical access and preserve
  uncertainty across them. The CLI and `SpiDev` open channels without external
  selects.
* The setup polarity mask is the declared wiring; `capabilities.cs_high`
  reflects the latest validated INFO.
* `openhidbus.spi.verify_spidev_settings` checks a current INFO snapshot
  against a trusted polarity mask and the automatic-select, four-wire,
  zero-delay profile without accessing the device.

### Clock, configuration and INFO

* The handle provides `get_i2c_info`, `get_spi_info`, `i2c_set_clock`,
  `spi_set_clock` and `spi_set_config`.
  Each command is sent once, then verified with INFO, and returns the accepted
  value and that INFO snapshot (`I2cClockResult`, `SpiClockResult`,
  `SpiConfigResult`). None of them reserves the setting for later.
* Every transaction reads fresh INFO under the channel gate and requires Ready.
  No transaction implicitly prepares settings, a clock or a reset. An I²C rate
  must match the current rate exactly; a SPI ceiling must admit the current
  clock, and supplied SPI settings must match INFO. A mismatch is rejected
  before Output. Explicit setters still send and confirm their command.
  SPI has no confirmed-ceiling cache; selecting a rate under a ceiling belongs
  to `spi_set_clock`, not a later transfer.
* Reading INFO does not synchronize the stream or clear pending recovery. A
  ready channel may still be busy with an earlier request and drop a new one;
  a late response that matches a new request can be mistaken for it.
* After a clock or configuration command returns `BUS_TIMEOUT` or
  `BUS_ERROR`, its control operation immediately checks INFO against the
  pre-command state, clock and SPI settings. If those cannot be confirmed,
  the transport blocks that channel for the session. The original control
  error and any verification failure are preserved.
* An uncertain clock or configuration outcome blocks the channel for the rest
  of the session instead of replaying the command. So does an Input report
  whose order relative to another channel's END handoff cannot be determined.
* Adapter control reads reset status without writing. Once
  `REBOOTING` is observed, the session blocks Output and requires
  rediscovery, even if `READY` is read later. INFO from another session raises
  `SessionMismatchError`. A change to a channel's fixed capabilities or limits
  requires rediscovery; mutable clock/settings changes are checked against the
  next transaction's expectations without automatic reconfiguration.

### Error details

The README lists the error types and errno values. `DeviceError` also has the
peer `status`, the confirmed write count (`0xffff` when unknown) and reliable
partial read data; `COUNT_ERROR` includes the received Count. `INTERNAL`
(`0x15`) is a valid response meaning the outcome is unknown and no safe state
was established; it blocks the channel until an authorized reset.

Exceptions can carry these attributes:

| Attribute | Meaning |
| --- | --- |
| `channel_info` | INFO read after the error. If that read fails, the original error is kept. |
| `cleanup_errors` | Failures during INFO reading, cleanup or invalidation. If invalidation failed, other users of the channel may not have been stopped. |
| `control_result` | A clock or configuration response whose INFO check did not complete. The command is never replayed. |
| `confirmed_clock_result` | An earlier explicit CLI clock command accepted and confirmed before a later failure. |
| `spi_configuration_result` | An earlier explicit CLI configuration command accepted and confirmed before a later failure. |
| `bus_operation_not_submitted` | The dependent CLI bus operation was not attempted. Configuration and earlier traffic may still have executed. |
| `request_result` | A response committed before an interruption was handled. Any required INFO check still applies. |
| `completion_error` | A failure while resolving an interrupted request. |
| `request_not_submitted` | `True` when an interruption or clock failure happened before the request was sent. |
| `write_error` | The Output failure being resolved when an interruption arrived. |

None of these results reserves a setting or proves that stale traffic is
absent. Once a channel call starts, an unexpected exception becomes
`CompletionUnknownError` with the original as its cause, and the channel is
invalidated. An interruption is re-raised as is, but completion may be
unknown. A later call on the same handle checks fresh INFO first. Errors are
logged by type only, without payloads.

### Deadlines and close

* A response observed at or after the channel's total-wait limit is reported as
  completion unknown. `open_adapter(total_wait_allowance_ms=...)` sets the
  budget added to the advertised `operation_ms`: 31,000 ms by default, 1,001
  to 4,294,967,295 ms accepted. Because HIDAPI supplies no reliable per-device
  suspend observer, Python uses this one suspend-inclusive total limit rather
  than a separate active-time response deadline. It does not guarantee that a
  response arrives before the limit.
* Bus access needs a suspend-inclusive monotonic clock (Linux
  `CLOCK_BOOTTIME`, macOS `CLOCK_MONOTONIC_RAW`, Windows
  `QueryPerformanceCounter`) and is refused without one. If the clock fails
  before Output, `request_not_submitted` is set and a later operation may
  proceed once it works.
* If a caller is interrupted after Output starts, the call keeps waiting until
  the response resolves or the limit expires. An unresolved write stays
  blocked, an unattributed response is never presented as a result, and a
  native call that may still finish keeps its worker quarantined.
* After an uncertain Output failure, no further fragments are sent. The
  session keeps reading until the limit, keeps the failure and any
  unattributed response, and blocks the channel.
* A second native call of the same kind while one is waiting is rejected. A
  diagnostic read that finds the shared handle busy fails as not attempted,
  with the reason kept in the error.
* `close()` rejects new I/O and waits for started native calls, so it can wait
  indefinitely, including from a context manager.
  `adapter.close(native_wait_timeout=seconds)` bounds that wait and the wait
  for a concurrent close; a zero wait gets one 10 ms cleanup turn. On timeout,
  `TimeoutError` is raised, I/O is not cancelled, and the handle stays open
  until a later `close()`. Do not reopen the interface while old I/O is still
  active. A timed-out native call is not cancelled and may still complete;
  never replay it or reopen the interface while it is active.

### HIDAPI backend

* HIDAPI 0.15 is the minimum because it adds `get_report_descriptor`; there
  is no upper bound. The backend uses only enumeration, open,
  report-descriptor, Feature and interrupt report calls. It never reads sysfs
  or resets USB.
* Adapters are selected by OHBP Usage Page and Usage, never by VID/PID or
  enumeration order. On Linux the `hidraw` module is used and the kernel HID
  driver stays attached. The libusb-based `hid` module is never used there,
  because it reports no usage fields and so finds no adapters.
* The report-descriptor profile is checked against Device Identity before any
  channel Output; on Windows, HIDAPI rebuilds the descriptor from OS-parsed
  capabilities. A mismatch names the first wrong report; the firmware's HID
  descriptor must be fixed. During opening, a malformed descriptor, Device
  Identity or System Reset report is a `TransportError` marked as an invalid
  adapter report, and the CLI points to the firmware rather than a retry.
  USB interface, speed and endpoint properties are
  not visible through HIDAPI and are not checked.
* A request longer than one report is sent as several Output reports on one
  handle, each completing before the next. Nothing follows a failed or
  uncertain write.
* `AdapterStatus` combines the identity validated at opening with fresh System
  Reset status; it is not an atomic device snapshot or proof of safe bus access.
  Read channel INFO separately. Repeated raw transfers reuse active channel INFO;
  the first raw settings command also needs its channel bootstrap read before
  the channel-gated pre-command and post-command checks.
* OS permissions or exclusive opens may help, but the library cannot keep
  other HID clients away; see the
  [USB session rules](../../docs/reference/openhidbus-protocol.md#usb-sessions).

### Recovery and reset

The library never resets implicitly, and the host never issues a USB reset.

* **Channel reset.** `i2c_reset` and `spi_reset` take `ChannelResetAuthorization`,
  which requires caller-supplied
  evidence that the history is synchronized and the reset is safe for the
  board, plus the clock history needed to verify the result.
* **System Reset.** `device_reset` requires board-wide
  safety and prior-reset exclusion evidence, stops channel Output and writes
  report `0x02` once; a completed write confirms acceptance only.
  There is no automatic reset recovery API. Close the old handle and use an
  explicit, bounded caller workflow to re-identify the same physical adapter
  and confirm `Ready` before further bus work. Fresh acquisition validates
  identity and `Ready`, but cannot establish physical identity by itself.
  A new session alone never proves restart, and `Ready` confirms an accepted
  reset only when acceptance was known. A timed-out native write may still
  execute; never repeat it automatically. Identity has no serial number, so
  keep other identical adapters detached.
  The reset CLI exits 0 for accepted submission only and does not wait for
  re-enumeration. The opt-in hardware reset test verifies submission, not
  restart or physical recovery.
* An inhibited or resetting channel, or a valid `INTERNAL` or
  `CONTROLLER_INHIBITED` response, blocks bus work until a synchronized,
  authorized reset passes its INFO check. Reopening or resetting alone does
  not prove that earlier traffic is gone.

### Custom channel implementations

`I2cChannel` and `SpiChannel` are interfaces, not USB implementations or
conformance guarantees. They describe only the methods required by injected
SMBus/SpiDev channels; native information, settings, reset and select-cleanup
operations belong to `Adapter`, not another compatibility interface.
The facades and test fakes use them; the CLI loads no
caller-supplied code. An implementation must follow the
[host reference](../../docs/reference/openhidbus-host.md) and:

| Area | Requirement |
| --- | --- |
| Selection and session | Validate the single OHBP interface, Device Identity, descriptor and reset status at opening; validate each used channel's INFO before its first Output. Reject ambiguous selection and serialize operations through one adapter session. Preventing other clients is the user's job. |
| Reports | Derive report IDs from the identity counts, normalize backend report-ID conventions, validate 64-byte reports and keep request, sequence and failure state per channel. Allow one outstanding request per channel and correlate channel, sequence, command and target. |
| Preparation and deadlines | Enforce readiness, validate clock responses and confirm required INFO. Document when stale traffic cannot be excluded; INFO and authorization do not prove synchronization. Apply finite deadlines. |
| I²C | Keep each transfer as one transaction, including write-read boundaries. Check limits and capabilities first. Advertise `transfer_counted()` and `probe_read()` only when their sentinel forms are implemented. Return validated `I2cTransferResult` values. |
| SPI | Treat speed as a ceiling, confirm the committed clock, validate it and its INFO before bus activity, and keep one select interval per exchange. Keep mode, bit order, polarity and duplex exact; read-only exchanges send zero fill. Return `SpiExchangeResult`. |
| Failure and recovery | Keep peer status and reliable progress. Treat transport failure or a lost or invalid response as unknown completion, invalidate the channel so every user sees it, and never retry or reset implicitly. Raise `UnsupportedOperationError` only before submission and `DeviceError` only for a valid peer response. |

`DeviceIdentity.from_report`, `I2cInfo.from_report`, `SpiInfo.from_report` and
the project's private `_frame`/`_stream` codecs handle protocol bytes. These
wire helpers are implementation details, not a supported application API. They
do not establish descriptor validity, a clean session, clock state or safe
delivery. A reassembly or correlation failure must invalidate the channel.
