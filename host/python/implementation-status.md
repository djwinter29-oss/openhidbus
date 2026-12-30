# Python host implementation status

This is an implementation snapshot. It does not define an architecture or add
requirements. The [shared host architecture](../../docs/design/host-architecture.md)
owns host responsibilities and decisions; the
[protocol](../../docs/reference/openhidbus-protocol.md) owns the wire, and the
[host reference](../../docs/reference/openhidbus-host.md) owns generic host
guidance. The [Python README](README.md) documents the public API and CLI.

## Project state

The `openhidbus` package contains the native I²C and SPI
APIs, partial SMBus- and spidev-style facades, process-isolated HIDAPI
discovery and direct sessions, System Reset with bounded recovery, and the
`ohbp` CLI. The CLI provides `device list`, `device info`, `device reset`,
`i2cget`, `i2cset`, `i2ctransfer`, `i2cdetect` and `spidev_test`. The shared host architecture remains the completion target for this
implementation. Tests and recorded runs are evidence only for the exact code
and backend combinations they exercised.

## Responsibility mapping

| Shared responsibility | Python implementation |
| --- | --- |
| Native API and compatibility facades | `src/openhidbus/__init__.py`, `adapter/facade.py`, `i2c/channel.py`, `i2c/smbus.py`, `i2c/message.py`, `spi/channel.py`, `spi/spidev.py` |
| CLI composition | `src/openhidbus/cli/`: `arguments.py`, `app.py`, `i2c_tools.py` and strict board settings in `configuration.py`; the CLI calls the public library and does not implement a separate protocol stack |
| Adapter information | `adapter/information.py` composes validated Identity, reset status and channel INFO snapshots |
| Discovery, admission and session lifetime | `session/connection.py`, `session/lifetime.py` and `session/channels.py` |
| Bounded waits for native calls | `session/native.py` reserves Output, Input, management and diagnostic caller workers |
| Request framing, correlation and delivery state | `session/requests.py`, `session/tracking.py`, shared `codecs.py`, and bus-specific `commands.py` modules |
| I²C preparation and operation policy | `i2c/host_channel.py`, with pure codecs in `i2c/commands.py` and `i2c/info.py` and input checks in `i2c/validation.py` |
| SPI preparation and operation policy | `spi/host_channel.py`, with pure codecs in `spi/commands.py` and `spi/info.py` and input checks in `spi/validation.py` |
| HIDAPI transport | `backends/hidapi.py`, report-descriptor checks in `backends/descriptor.py`, and the process-owned handle in `backends/hidapi_process.py` and `backends/hidapi_process_owner.py` |
| Physical recovery authorization | `session/reset.py`; reset behavior remains caller-directed and fail-closed |

Dependency direction is CLI and compatibility facades, then adapter and bus
APIs, then session, then backend. Session and backend modules do not import the
CLI or compatibility facades. Protocol codecs do not access HID, clocks,
threads or application policy.

## Current scope

- Python 3.10 or later, with HIDAPI optional.
- Native I²C and SPI channel operations with explicit capabilities and
  validated INFO.
- Optional SMBus- and spidev-style subsets; these are not drop-in package
  replacements.
- Read-only discovery and explicit `unverified_bus_io=True` admission for
  Linux direct bus access. The user remains responsible for excluding
  competing software and accepting unknown prior traffic.
- Conservative report-declaration checks before direct Output. USB interface
  and endpoint properties are not visible through HIDAPI and are not checked.
  Windows and macOS do not receive direct bus admission; they retain
  discovery, information reads and System Reset after the same
  report-declaration check.
- On Linux the backend loads the `hidapi` package's `hidraw` module when
  available; its `hid` module uses libusb, which reports no usage fields and
  therefore yields no candidates.
- Any HIDAPI release from 0.15 onwards is accepted, with no version gate or
  upper bound; 0.15 is the first release with `get_report_descriptor`, which
  the report-declaration check needs. A child process owns its
  C-level handle, so a blocked `hidapi` call or open/close cannot hold the host
  interpreter. Normal calls are serialized on one process-owned handle. At
  open, the host tries a second process-owned handle on the same path for
  failure diagnostics; if the OS or binding refuses it, diagnostics fall back
  to the main handle and fail fast as explicitly not attempted while the
  owner is busy. The backend is a HID wrapper only; it reads no sysfs entries
  and opens no OS-level hidraw or USB device descriptors outside HIDAPI.
  Owner processes are terminated with the parent
  on normal
  shutdown; an incomplete close remains an explicit cleanup-pending failure
  until the child exits.
- Reserved Output, Input, management and diagnostic caller workers provide
  independent waits and retain late calls. Later use of an occupied worker is
  rejected rather than queued.
- The two isolation layers solve different problems. The owner process keeps
  native HIDAPI calls, which can block while holding the interpreter lock,
  out of the host interpreter. The caller workers bound each caller's wait,
  because a blocking pipe read to the owner cannot portably time out. The
  separate diagnostic owner, when the second open succeeds, lets a failure diagnostic read
  Feature reports while the main owner is busy. Removing either layer
  would allow a stuck native call to stall the caller indefinitely.
- An Output END handoff waits for any in-progress Input read to finish and new
  reads wait for the handoff, so Input observed by a read is never ambiguous
  with respect to a concurrent request's END handoff. Reads use 20 ms slices
  to bound that wait. If the request's total-wait deadline expires first, the
  overlap rule still treats the Input as unattributable.
- The owner process's stderr is captured; when the owner becomes unavailable,
  its last diagnostic line (for example, an import failure) is appended to
  the error. Malformed or truncated owner responses are transport failures.
- The admitted HIDAPI profile allows single-frame Output. Fragmented requests
  fail before submission until backend ordering evidence exists; a backend
  that does not declare fragmented-Output support is treated as lacking it.
- Per-channel operation gates, framed request correlation, provisional
  responses, uncertainty-preserving errors, and bounded caller-visible waits.
- SPI exchange requires a trusted board-wide polarity mask. Automatic-select
  use requires a no-external-selects declaration; external-select use requires
  a caller-supplied coordinator that receives preparation, the actual outcome
  and reset, abort, session-change and session-close notifications.
- Channel reset is available with explicit synchronized-history, board-safety
  and clock-history evidence. System Reset is available through an explicit
  authorization object and fences Output after one Feature write; the firmware
  reset re-enumerates USB. The host issues no OS-level USB reset. The CLI
  exposes it as the confirmed `ohbp device reset` command on Linux, Windows
  and macOS; Windows and macOS reset is exercised only by fake-backed tests.
- `HidAdapter.wait_for_system_reset` provides bounded System Reset recovery.
  It closes the old session, retries discovery (including session changes
  during discovery) until its bound expires, and accepts an adapter whose
  identity fields match with a new session ID. Device Identity has no serial
  number, so this confirms a compatible adapter rather than the same physical
  unit. A changed HID path is followed only when exactly one candidate is
  present. A reset write is never repeated automatically and does not prove
  that physical effects are gone.

## Remaining implementation gaps

- Verified cross-process handover and a process broker are not implemented.
- Backend evidence is not complete for every OS and HIDAPI version. Linux has
  the strongest current admission checks; packaging and fake-backed tests do
  not establish native transport ordering, queue loss, suspend or reconnect
  behavior.
- Direct bus access is not admitted on Windows or macOS, and fragmented
  Output is not admitted on any backend, until native Output ordering and
  delivery evidence exists.
- No native Windows or macOS run, and no physical System Reset run, has been
  recorded.
- No physical I²C/SPI transaction, timing, suspend, competing-client or
  external-select fixture has established conformance.

## Verification

The following local checks cover Python-independent codecs and fake-backed host
behavior:

```sh
python3 -m pytest --cov=openhidbus --cov-fail-under=92
python3 -m ruff check src tests
python3 -m mypy
python3 -m build
```

The build uses Hatchling and hatch-vcs. The version comes from the repository's
`vX.Y.Z` release tag; untagged builds get a development version. No release
tag exists yet. `openhidbus.__version__` reads the installed distribution
metadata, so it matches `pip show openhidbus`, and falls back to `0.0.0-debug`
when the package is not installed. Ruff enforces a McCabe complexity limit of
12 (`pyproject.toml`). Pytest treats warnings as
errors, and `mypy` checks the sources strictly and the tests for imports and
calls.

The `Python host` workflow runs on pull requests:

- A quality job runs Ruff and runs mypy for Linux, Windows and macOS at
  Python 3.10 and 3.14.
- A test job runs on Ubuntu, Windows and macOS with Python 3.10, 3.11, 3.12,
  3.13 and 3.14, each with the oldest supported HIDAPI (0.15) and the latest release
  (30 jobs). Each job checks the
  installed dependencies and HIDAPI version, and runs the tests with at least
  92% line coverage. These include
  `tests/integration/test_hidapi_runtime.py`, which loads the real HIDAPI
  binding, starts the process owner, enumerates devices and runs
  `ohbp device list` without opening an adapter.
- Each test job also builds the wheel and source distribution, installs each
  into an isolated target, and runs `ohbp --help` and the installed-package
  smoke test. It then checks that `openhidbus.__version__` equals the built
  version derived from git.

Hosted runners have no adapter, so CI does not exercise hardware I/O.

On 2026-12-30, a local Linux run of these checks on the working tree passed
980 tests with 2 skipped and 94.6% line coverage, with clean Ruff and mypy
results and a successful build.

With an exclusively selected physical adapter and HIDAPI 0.15 or later installed, run
the opt-in native discovery check:

```sh
OPENHIDBUS_HID_PATH=/path/to/hid-interface \
  python3 -m pytest tests/integration/test_hidapi_native.py
```

The second integration case is separately authorized and changes only the
selected channel clock; it verifies one complete interrupt Output/Input and
post-command INFO cycle without starting a bus transaction:

```sh
OPENHIDBUS_HID_PATH=/path/to/hid-interface \
OPENHIDBUS_CONFIRM_CLOCK_CHANGE=1 \
OPENHIDBUS_I2C_CHANNEL=0 \
OPENHIDBUS_I2C_RATE_HZ=100000 \
  python3 -m pytest tests/integration/test_hidapi_native.py
```

On 2026-12-29, that process-isolated check passed on Linux
`7.0.0-42-generic` x86-64 with Python 3.14.4 and HIDAPI 0.16.0. The selected
adapter reported board `Pico 2`, MCU `RP2350`, unknown firmware version, one I²C
channel and one SPI channel. Its 76-byte descriptor contained eight matching
report declarations, and System Reset status was `READY`. The run issued no
channel Output, changed no clock or configuration, and does not establish
interrupt I/O, bus transactions, suspend, reconnect or physical behavior.
On the same day, the installed HIDAPI 0.15.0 profile also passed the same
process-isolated read-only discovery check against that adapter, including its
single-open limitation and full `device info` CLI path.

They are regression and quality checks, not native USB, OS-backend or hardware
conformance evidence. Run the applicable current-contract scenarios from the
[conformance map](../../docs/reference/openhidbus-conformance.md) separately for
each OS, HIDAPI version and hardware fixture. Record the exact code, versions,
fixture, executed cases, results and omissions.
