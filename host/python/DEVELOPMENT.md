# OpenHIDBus Python host development

This guide is for contributors. The [README](README.md) describes the package
for users, including its [limitations](README.md#limitations).

## Project outline

The [shared host architecture](../../docs/design/host-architecture.md) owns
host responsibilities and decisions. This section maps them to Python modules;
the mapping does not mean every architecture target is implemented. The
README's [limitations](README.md#limitations) list the targets that are not.

### Responsibility mapping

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

### Module boundaries

Dependencies run from the CLI and compatibility facades to the adapter and bus
APIs, then the session, then the backend. The CLI composes the bus APIs with
the adapter facade and does not import the session or backend. Session and
backend modules import neither the bus packages, the compatibility facades nor
the CLI.

The I²C and SPI packages share channel interfaces, capabilities, input
validation and a bus-specific API facade (`SMBus` or `SpiDev`); I²C also has
an `I2cMessage` type. Each bus package keeps its pure INFO and capability
models in `info.py`, its command and response codecs in `commands.py`, and its
host channel wrapper in `host_channel.py`.

`codecs.py` contains the shared report and stream codecs. Codecs do not access
HID, clocks, threads or application policy, and remain usable without the
optional HIDAPI binding.

### Test layout

Test directories mirror the source packages, and test names start with the
source module name. A source module may have multiple focused test files.
Real-HIDAPI and opt-in hardware tests live in `tests/integration/`, shared
vectors in `tests/vectors/`, and distribution, import and version checks at the
test root.

## Development

Python 3.10 or later is required. From this directory:

```sh
python3 -m pip install -e '.[hid,test,quality]' build
python3 -m pytest --cov=openhidbus --cov-fail-under=92
python3 -m ruff check src tests
python3 -m mypy
python3 -m build
```

To run the same checks as pull-request CI, use the validation script from the
repository root. Run it in a dedicated virtual environment, because the `deps`
step runs `pip check` across every installed package:

```sh
python3 tools/validation/test-python-host.py
python3 tools/validation/test-python-host.py lint types
python3 tools/validation/test-python-host.py deps --hidapi-version 0.15
python3 tools/validation/test-python-host.py package --no-build-isolation
```

Without arguments it runs every step in order: `lint` (ruff), `types` (mypy for
Linux, Windows and macOS at Python 3.10 and 3.14), `deps` (`pip check` and the
installed HIDAPI version), `tests` (pytest with the coverage minimum) and
`package`. The `package` step builds both distributions in a temporary
directory, installs each into an empty target, and runs `ohbp --help` and the
installed smoke check. It then runs the installed `ohbp device list` and
`ohbp device info` through the native HIDAPI backend. These commands only
enumerate and read adapter information. Without an adapter, `device info`
must report that none was found; any other failure fails the step. It also confirms that the installed version matches the
built version and was derived from git. `--no-build-isolation` builds with the
installed `hatchling` and `hatch-vcs` instead of downloading them.

`build`, `ruff` and `mypy` are development tools, not runtime dependencies.
The `hid` extra installs the `hidapi` binding. Pytest treats warnings as
errors, `mypy` checks the sources strictly and the tests for imports and
calls, and Ruff enforces a McCabe complexity limit of 12.

The version comes from the repository's `vX.Y.Z` release tag through
hatch-vcs; untagged builds get a development version. `openhidbus.__version__`
reads the installed distribution metadata, so it matches `pip show
openhidbus`, and falls back to `0.0.0-debug` when the package is not
installed.

To smoke-test a wheel or source distribution manually, install it into an
empty target directory, then run:

```sh
PYTHONPATH=/path/to/target python3 tests/installed_smoke.py /path/to/target
```

The check verifies the imported package location, typing marker, codecs, and
fake-backed I²C and SPI CLI calls. The default pytest suite also builds both
distributions in temporary targets and exercises the installed library and
CLI with fake channels. These checks do not exercise HID or hardware. The test
extra includes the build tools.

### Continuous integration

The `Python host` workflow runs the validation script on pull requests:

- Ruff, and mypy for Linux, Windows and macOS at Python 3.10 and 3.14.
- Tests with the coverage minimum on Ubuntu and Windows with Python 3.10 and
  3.14, and on macOS with Python 3.14, each with the oldest supported HIDAPI
  (0.15) and the latest release (10 jobs). The tests are fake-backed, except
  `tests/integration/test_hidapi_runtime.py`, which loads the real HIDAPI
  binding, starts the process owner and enumerates devices.
- The `package` step on every test job, including the native `device list`
  and `device info` check.

Hosted runners have no adapter, so CI does not exercise hardware I/O. These
are regression and quality checks, not native USB, OS-backend or hardware
conformance evidence.

## Hardware tests

These tests are opt-in and need an exclusively selected physical adapter and
HIDAPI 0.15 or later. The read-only native discovery check opens the adapter,
validates its descriptor and reads adapter information:

```sh
OPENHIDBUS_HID_PATH=/path/to/hid-interface \
  python3 -m pytest tests/integration/test_hidapi_native.py
```

The second case is separately authorized and changes only the selected
channel clock. It verifies one complete interrupt Output/Input and
post-command INFO cycle without starting a bus transaction:

```sh
OPENHIDBUS_HID_PATH=/path/to/hid-interface \
OPENHIDBUS_CONFIRM_CLOCK_CHANGE=1 \
OPENHIDBUS_I2C_CHANNEL=0 \
OPENHIDBUS_I2C_RATE_HZ=100000 \
  python3 -m pytest tests/integration/test_hidapi_native.py
```

For conformance evidence, run the applicable current-contract scenarios from
the [conformance map](../../docs/reference/openhidbus-conformance.md)
separately for each OS, HIDAPI version and hardware fixture. Record the exact
code, versions, fixture, executed cases, results and omissions below.

### Recorded runs

On 2026-12-29, the read-only native discovery check
(`tests/integration/test_hidapi_native.py`) passed on Linux
`7.0.0-42-generic` x86-64 with Python 3.14.4 and HIDAPI 0.16.0. The selected
adapter reported board `Pico 2`, MCU `RP2350`, unknown firmware version, one
I²C channel and one SPI channel. Its 76-byte descriptor contained eight
matching report declarations, and System Reset status was `READY`. The run
issued no channel Output, changed no clock or configuration, and does not
establish interrupt I/O, bus transactions, suspend, reconnect or physical
behavior. On the same day, HIDAPI 0.15.0 also passed the same check against
that adapter, including its single-open limitation and the full `device info`
CLI path. The clock-change case has no recorded run. Earlier, a discovery-only
smoke check found a reference Pico 2 before the current direct-access
implementation, and a Linux/Pico 2 check validated bus-enabled discovery after
flashing without issuing bus Output.

### Evidence gaps

- Native backend evidence is limited. CI loads the real HIDAPI binding, starts
  the process owner and enumerates devices on Linux, Windows and macOS, but
  with no adapter attached. No adapter has been tested on Windows or macOS,
  and no test establishes native report ordering, report loss, suspend or
  reconnect behavior. This evidence is required before direct bus I/O on
  Windows and macOS or multi-report Output can be admitted.
- No physical System Reset has been confirmed. On 2026-12-30, one
  `ohbp device reset` on Linux to the Pico 2 adapter was accepted, but the
  adapter returned the same session ID, so the command did not confirm the
  restart. Whether the adapter rebooted, and whether the firmware generates a
  new session ID after a reboot, has not been determined.
- No physical I²C or SPI transaction, timing, competing-client or
  external-select fixture has established conformance.
