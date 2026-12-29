# Python host implementation status

This is an implementation snapshot. It does not define an architecture or add
requirements. The [shared host architecture](../../docs/design/host-architecture.md)
owns host responsibilities and decisions; the
[protocol](../../docs/reference/openhidbus-protocol.md) owns the wire, and the
[host reference](../../docs/reference/openhidbus-host.md) owns generic host
guidance. The [Python README](README.md) documents the public API and CLI.

## Project state

The package is pre-alpha. It contains the native I²C and SPI APIs, partial
SMBus- and spidev-style facades, the `ohbp` CLI, HIDAPI discovery and direct
sessions. The shared host architecture remains the completion target for this
implementation. Tests and recorded runs are evidence only for the exact code
and backend combinations they exercised.

## Responsibility mapping

| Shared responsibility | Python implementation |
| --- | --- |
| Native API and compatibility facades | `src/openhidbus/__init__.py`, `adapter/`, `i2c/channel.py`, `i2c/smbus.py`, `spi/channel.py`, `spi/spidev.py` |
| CLI composition | `src/openhidbus/cli/`; the CLI calls the public library and does not implement a separate protocol stack |
| Adapter information | `adapter/information.py` composes validated Identity, reset status and channel INFO snapshots |
| Session and channel lifetime | `session/connection.py`, `session/lifetime.py` and `session/channels.py` |
| Request framing, correlation and delivery state | `session/requests.py`, shared `codecs.py`, and bus-specific `commands.py` modules |
| I²C preparation and operation policy | `i2c/host_channel.py`, with pure codecs in `i2c/commands.py` and `i2c/info.py` |
| SPI preparation and operation policy | `spi/host_channel.py`, with pure codecs in `spi/commands.py` and `spi/info.py` |
| HIDAPI transport | `backends/hidapi.py` and `backends/descriptor.py` |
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
- Conservative report-declaration checks and mapped Linux interface/endpoint
  checks before direct Output. Windows, macOS and unmapped Linux paths do not
  receive direct bus admission.
- The admitted native profile supports HIDAPI 0.15 and 0.16. A child process owns its
  C-level handle, so a blocked `hidapi` call or open/close cannot hold the host
  interpreter. Normal calls are serialized on one process-owned handle and
  failure diagnostics use a separate process-owned handle for HIDAPI 0.16. For
  Linux direct-bus sessions using HIDAPI 0.15, an independently opened,
  read-only hidraw descriptor handles failure Feature reads. The selected USB
  interface must map to exactly one hidraw node or session admission fails.
  The read path avoids the HIDAPI process lock but shares the kernel HID device
  and control endpoint; a blocked ioctl retains its diagnostic worker, and the
  affected channel remains quarantined. The caller wait remains bounded, but
  timeout does not establish that the request stopped. HIDAPI 0.15 diagnostics
  outside direct-bus sessions still fail fast as explicitly not attempted if
  the process owner is busy. **Recommendation only, not a version restriction:**
  prefer HIDAPI 0.16 for a uniform process-owned diagnostic handle. HIDAPI 0.15
  remains supported and admitted. The hidraw path has fake-backed tests but no
  recorded physical validation. Owner processes are terminated with the parent
  on normal
  shutdown; an incomplete close remains an explicit cleanup-pending failure
  until the child exits.
- Reserved Output, Input, management and diagnostic caller workers provide
  independent waits and retain late calls. Later use of an occupied worker is
  rejected rather than queued.
- The admitted HIDAPI profile allows single-frame Output. Fragmented requests
  fail before submission until backend ordering evidence exists.
- Per-channel operation gates, framed request correlation, provisional
  responses, uncertainty-preserving errors, and bounded caller-visible waits.
- SPI exchange requires a trusted board-wide polarity mask. Automatic-select
  use requires a no-external-selects declaration; external-select use requires
  a caller-supplied coordinator that receives preparation, the actual outcome
  and reset, abort, session-change and session-close notifications.
- Channel reset is available with explicit synchronized-history, board-safety
  and clock-history evidence. System Reset is available through an explicit
  authorization object and fences Output after one Feature write. USB reset is
  not available.

## Remaining implementation gaps

- Verified cross-process handover and a process broker are not implemented.
- Backend evidence is not complete for every OS and HIDAPI version. Linux has
  the strongest current admission checks; packaging and fake-backed tests do
  not establish native transport ordering, queue loss, suspend or reconnect
  behavior.
- System Reset recovery is available through the bounded
  `wait_for_system_reset` workflow. It closes the old session, waits for a
  matching adapter and performs fresh discovery. A reset write is never
  repeated automatically and does not prove that physical effects are gone.
- No physical I²C/SPI transaction, timing, suspend, competing-client or
  external-select fixture has established conformance.

## Verification

The following local checks cover Python-independent codecs and fake-backed host
behavior:

```sh
python3 -m pytest
python3 -m ruff check src tests
python3 -m mypy src/openhidbus
python3 -m build
```

With an exclusively selected physical adapter and HIDAPI 0.15 or 0.16 installed, run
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
