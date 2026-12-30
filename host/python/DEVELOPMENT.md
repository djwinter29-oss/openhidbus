# OpenHIDBus Python host development

This guide is for contributors. The [README](README.md) describes the package
for users.

## Project outline

The [shared host architecture](../../docs/design/host-architecture.md) owns
host responsibilities and decisions. This section maps them to Python modules;
the mapping does not mean every architecture target is implemented.

### Responsibility mapping

| Shared responsibility | Python implementation |
| --- | --- |
| Native API and compatibility facades | `src/openhidbus/__init__.py`, `adapter/facade.py`, `i2c/channel.py`, `i2c/smbus.py`, `i2c/message.py`, `spi/channel.py`, `spi/spidev.py` |
| CLI composition | `src/openhidbus/cli/`: `arguments.py`, `app.py`, `i2c_tools.py`, error and recovery output in `reporting.py`, and strict board settings in `configuration.py`; the CLI calls the public library and does not implement a separate protocol stack |
| Adapter information | `adapter/information.py` composes validated Identity, reset status and channel INFO snapshots |
| Discovery, admission and session lifetime | `session/discovery.py`, `session/connection.py`, `session/lifetime.py` and `session/channels.py` |
| Bounded waits for native calls | `session/native.py` reserves Output, Input, management and diagnostic caller workers |
| Request framing, correlation and delivery state | `session/requests.py`, `session/tracking.py`, shared `codecs.py`, and bus-specific `commands.py` modules |
| I²C preparation and operation policy | `i2c/host_channel.py`, with pure codecs in `i2c/commands.py` and `i2c/info.py` and input checks in `i2c/validation.py` |
| SPI preparation and operation policy | `spi/host_channel.py`, with pure codecs in `spi/commands.py` and `spi/info.py` and input checks in `spi/validation.py` |
| HIDAPI transport | `backends/hidapi.py`, report-descriptor checks in `backends/descriptor.py`, the process-owned handle in `backends/hidapi_process.py` and `backends/hidapi_process_owner.py`, and their bounded frames in `backends/hidapi_frame.py` |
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

### HID process owner

The host process never calls the native binding. A short-lived child process
enumerates devices, and one child process owns the main HID handle and
serializes native calls; at open, a second child tries to open the same path as
a separate diagnostic handle and is closed if the OS or binding refuses it.
Each child runs in its own process group, so Ctrl-C reaches only the host,
which can then close the handle. The host and owner exchange length-prefixed
JSON frames of at most 1 MiB (`backends/hidapi_frame.py`) and treat malformed
or oversized frames as transport failures; output written by the binding goes
to the owner's diagnostic log rather than the frame stream. Reserved Output,
Input, management and diagnostic caller workers provide independent waits; an
occupied role rejects later work rather than queueing it, and a late call
retains the process owner and applicable channel quarantine.

The compatibility facades share one adapter session per selector through a
reference-counted registry in `adapter/facade.py`. Each selector has its own
open lock, so opening one adapter does not delay another. The registry counts
the facades holding its current adapter; if that adapter was closed elsewhere,
the next facade opens a replacement and earlier holders release the closed
adapter directly. Facades opened without `adapter=` enumerate on each open so
that a newly connected second adapter is reported rather than silently ignored.
A facade that is garbage-collected without `close()` releases its reference and
waits at most `_FINALIZER_CLOSE_WAIT_S` for the session to close. At interpreter
shutdown the finalizer skips close, because no close worker can start; the
owner process exits when its pipe from the host closes.

### Test layout

Test directories mirror the source packages, and test names start with the
source module name; a module may have several focused test files. Real-HIDAPI
and opt-in hardware tests live in `tests/integration/`, and the shared
current-contract vectors in `tests/vectors/`. Cross-cutting test files stay at
the test root: shared codec, vector, distribution, import and version tests,
plus `fixtures.py` and `installed_smoke.py`.

## Development

Python 3.10 or later is required. From this directory:

```sh
python3 -m pip install -e '.[hid,test,quality]'
python3 -m pytest --cov=openhidbus --cov-fail-under=92
python3 -m ruff check src tests
python3 -m ruff format --check src tests
python3 -m mypy
python3 -m build
```

`python3 -m mypy` checks the current platform; CI also passes `--platform`
(`linux`, `win32`, `darwin`) and `--python-version` (`3.10`, `3.14`).

To check a built distribution as a user would install it, run
`tools/validation/install-python-dist.py` from this directory. It creates a
fresh virtual environment, installs the wheel or sdist with the `hid` extra so
pip resolves its declared dependencies, runs `pip check`, and confirms that the
installed version matches the built version and was derived from git:

```sh
python3 -m build --outdir /tmp/ohbp-dist
python3 ../../tools/validation/install-python-dist.py wheel /tmp/ohbp-dist /tmp/ohbp-venv
/tmp/ohbp-venv/bin/ohbp --help
```

`build`, `ruff` and `mypy` are development tools, not runtime dependencies.
The `hid` extra installs the `hidapi` binding. Pytest treats warnings as
errors, `mypy` checks the sources strictly and the tests for imports and
calls, and Ruff enforces a McCabe complexity limit of 12.

The version comes from the repository's `vX.Y.Z` release tag through
hatch-vcs; untagged builds get a development version. `openhidbus.__version__`
reads the installed distribution metadata, so it matches `pip show
openhidbus`, and falls back to `0.0.0-debug` when the package is not
installed.

To smoke-test an installed distribution, run the check with that
environment's Python:

```sh
/tmp/ohbp-venv/bin/python tests/installed_smoke.py /tmp/ohbp-venv
```

The check verifies the imported package location, typing marker, codecs, and
fake-backed I²C and SPI CLI calls. The default pytest suite also builds both
distributions in temporary targets and exercises the installed library and
CLI with fake channels. These checks do not exercise HID or hardware. The test
extra includes the build tools.

### Continuous integration

The `Python host` workflow runs on pull requests in 5 jobs: Ubuntu and
Windows with Python 3.10 and 3.14, and macOS with Python 3.14. Each check is a
separate workflow step. Every job:

- runs the tests with the coverage minimum. The tests are fake-backed, except
  `tests/integration/test_hidapi_runtime.py`, which loads the real HIDAPI
  binding, starts the process owner and enumerates devices;
- builds the wheel and sdist, and installs each into a fresh virtual
  environment with `install-python-dist.py`, resolving the latest `hidapi`
  release from PyPI;
- runs the installed `ohbp --help` and the help of every subcommand;
- runs invalid commands and checks their exit status and message. Each fails
  validation before an adapter is opened;
- runs the installed smoke check with fake adapters;
- runs the installed `ohbp device list` and `ohbp device info` through the
  native HIDAPI backend. These commands only enumerate and read adapter
  information. Without an adapter, `device info` must report that none was
  found; any other failure fails the job.

The Ubuntu / Python 3.14 job also runs `ruff check`, `ruff format --check`,
and mypy for Linux, Windows and macOS at Python 3.10 and 3.14.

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

Record each run against real hardware or a native backend in
[docs/tests/records](../../docs/tests/records/readme.md), which lists the runs
performed so far and the format for new records.

### Evidence gaps

- Native backend evidence is limited. CI loads the real HIDAPI binding, starts
  the process owner and enumerates devices on Linux, Windows and macOS, but
  with no adapter attached. No adapter has been tested on Windows or macOS,
  and no hardware test yet covers multi-report Output, report loss, suspend or
  reconnect behavior.
- No physical System Reset has been confirmed with the current firmware.
  `ohbp device reset` confirms a restart only when the returning adapter has
  the same identity and a different session ID.
- No physical I²C or SPI transaction, timing, competing-client or
  external-select fixture has established conformance.
