# Python host implementation status

This snapshot describes the Python implementation, not a claim of full
conformance to the [protocol](../../docs/reference/openhidbus-protocol.md),
[host reference](../../docs/reference/openhidbus-host.md),
[host architecture](../../docs/design/host-architecture.md) or
[shared CLI profile](../cli-profile.md). The [README](README.md) is the user
guide; the [development guide](DEVELOPMENT.md) describes the implementation and
its checks. Verification gaps are listed separately below.

## Current implementation

| Area | Scope |
| --- | --- |
| Application and CLI | Read-only discovery and information work. I²C and SPI CLI frontends are present but fail closed because the bundled backend cannot prove safe channel Output. The CLI does not coordinate other processes. |
| OHBP API and codecs | `ohbp/__init__.py` exports only `get_adapter` and `AdapterHandle`. The handle provides decoded `get_device_info`, fresh I²C/SPI INFO with named statistics, adapter reset/re-identification and direct I²C/SPI operations. Raw report methods and channel engines are private. Engines are retained per channel, without duplicating backend request state; per-channel creation locks prevent duplicate initialization. SPI setup explicitly binds immutable board/select safety. Identity/session/layout changes fence the old handle. Reset evidence/outcome models live in `ohbp/reset.py`; wire codecs remain independent of I/O and application modules. |
| OHBP acquisition and adapter control | Private `ohbp/_adapter.py` binds `HidAdapter` to backend I/O and owns adapter status, authorized reset/re-identification and shared wrapper acquisition; `ohbp/_discovery.py` owns selection and opening. The separate adapter package is removed without a shim; the OHBP entry point still exports only `get_adapter` and `AdapterHandle`. `get_adapter()` selects the first matching candidate or returns `None` only for no match; opening, validation and timeout failures raise, without trying another candidate or retrying failed session validation. Exact selectors avoid unstable enumeration order. Opening reads identity/reset status without scanning channel INFO; it enables channel I/O only if the backend proves both safety guarantees, otherwise information remains available. Adapter-control `open_adapter()` and the CLI retain the single-candidate default. The adapter-wide INFO cache and `refresh()` scan remain removed. Physical recovery remains unverified. |
| Language API | The `i2c/` and `spi/` packages retain bounded `smbus2`- and `spidev`-style wrappers, argument/return conventions and message objects. Wrappers and CLI bus operations use the unified handle, without parsing reports. Closing a wrapper leaves a supplied adapter's engine usable; internally acquired adapters remain shared and close with their last wrapper. Default wrapper selection uses the first candidate; explicit selectors remain supported. Unsupported operations are rejected rather than split or emulated. See the [API profiles](../api-profiles.md) for intentional differences. |
| Channel execution | OHBP native channels own bus preparation, confirmation, raw command-family checks, INFO observation and protocol recovery. `_channels.py` coordinates backend shared Input dispatch, framing, deadlines, failure reporting and recovery restrictions. Each existing `HidChannel` owns its request state and sequence; the separate request tracker, second channel map and duplicated limits remain removed. Channel access is enabled only when the backend proves Output/Input initiation ordering and a clean traffic boundary for the active session. Sequence history is not transferred between owners. Callers must separately ensure exclusive ownership; `bus_io=True` does not coordinate other processes or establish ownership. The bundled backend proves neither traffic guarantee, so channel requests are refused before sequence reservation or Output. |
| Backend | `backend.py` directly implements `HidApiBackend` and remains separate from OHBP acquisition and reset policy. The separate adapter package, runtime, umbrella forwarding API and backend/channel contract layer are removed, not retained as aliases. The backend fences shared I/O during reset submission. `_hid_io.py` retains bounded native calls and late cleanup. HIDAPI is a required dependency and is imported and called in-process; Linux selects hidraw and other platforms select the HID binding. Native calls cannot be cancelled and are not process-isolated. The bundled backend declares both required channel-Output guarantees unavailable. Available HIDAPI bus type and interface metadata is inspected. |
| SPI selection | `spi_setup` accepts a caller-supplied external-select coordinator and supplies the selected line, active polarity and SPI mode. Verified attribution means the peer response was correlated, not that physical SPI activity has stopped; `INTERNAL` may remain physically active. Session lifecycle events are reported. Cleanup runs as retained asynchronous work exposed through `get_spi_cleanup`, including after close; later work is refused while pending or failed. The library treats successful cleanup as caller evidence that select is inactive and disarmed; it cannot observe physical pins. |

The public API no longer offers unverified-history opt-in or same-session
handover. Exclusive ownership does not prove that earlier host-buffered
traffic is absent, and a backend traffic-boundary guarantee does not coordinate
other owners. Until the bundled backend can establish both required
Output-safety guarantees, bus I/O remains unavailable rather than accepting
caller acknowledgement as proof.

## Implementation gaps

These are observed implementation limitations or gaps against the target,
not claims that the rest of the implementation is complete.

| Priority | Area | Gap and impact |
| --- | --- | --- |
| High | Output safety | The bundled HIDAPI backend cannot prove Input/Output initiation ordering or a clean boundary that excludes old traffic for the active protocol session. `get_adapter()` returns an information handle, but its channel operations are refused before sequence reservation or Output. Internally acquired wrapper adapters and CLI bus opens fail closed. Fragmented Output also remains unsupported. A future backend must establish both safety guarantees before enabling channel I/O. |
| High | External-select safety | The coordinator contract receives the requested SPI mode and must confirm inactive/disarmed state before its cleanup returns. The library cannot independently verify the board's physical select or clock state. Hardware-specific evidence and cross-session owner continuity remain necessary. |
| Medium | Suspend and USB endpoint evidence | HIDAPI exposes no endpoint descriptor, interface class/subclass/protocol or per-device suspend observer, and the implementation does not request a USB power hold. Explicitly reported non-USB bus types are rejected and available interface metadata is validated. The host uses one suspend-inclusive total-wait limit instead of claiming an active-time response deadline. Real endpoint layout, selective suspend and clock behavior still require OS/backend evidence. |

The external-select coordinator is caller-supplied: a caller must retain and
apply board-specific safety evidence across close, disconnect and session
change. A new session or an INFO snapshot alone does not show that selects
are disarmed or that earlier work cannot produce clocks. The API notifies the
coordinator of channel and session closure, but does not transfer or verify
board state across owners.

## Verification gaps

Earlier results below retain their original provenance; descriptions of
earlier package ownership are historical, not the current layout.

- Merging the adapter package into OHBP passed 1,153 tests with 8 skipped
  and 94.75% coverage (92% required), including wheel/sdist smoke checks.
  Acquisition, adapter status, backend binding and reset/re-identification
  now live in private OHBP modules. Structural tests verify that the old
  package cannot be imported, the public entry point remains unchanged,
  wire codecs stay pure and only the private acquisition owners depend on
  backend I/O. Ruff, formatting and mypy passed. No hardware fixture was
  opened; backend Output restrictions and recovery safeguards are unchanged.
- The unified-handle API passed 1,152 tests with 8 skipped and 94.76%
  coverage (92% required), including wheel/sdist smoke checks. Tests cover
  zero/one/multiple-candidate acquisition, exact selection, first-open failure
  propagation, no retry on failed session validation, bounded late cleanup,
  fresh named statistics, direct I²C/SPI operations and wrapper engine reuse.
  SPI tests verify one wire transaction with exact duplex, mode and fill,
  immutable board/coordinator binding and session-close notification.
  Existing reset authorization, uncertainty and recovery tests use the new
  handle API. Ruff, formatting, mypy and whitespace checks passed. Pylance
  found all three resolved SPI-transfer callers compatible. No hardware
  fixture was opened; backend Output restrictions remain unchanged.
- The OHBP ownership move passed 1,130 tests with 8 skipped and 94.96%
  coverage (92% required), including wheel/sdist smoke checks. Tests cover
  typed Feature reads, fresh INFO without scans, identity/session fencing,
  native channel opening and correlated transfers, reset wire validation and
  authorization, wrapper API boundaries and unchanged channel recovery.
  Ruff, formatting, mypy and whitespace checks passed. Wire codecs remain
  independent of I/O and application modules; native protocol execution is in
  OHBP, with backend shared I/O and caller-supplied board safety unchanged.
  No hardware fixture was opened.
- Removal of the adapter runtime package passed 1,118 tests with 8 skipped
  and 94.92% coverage (92% required), including wheel/sdist smoke checks.
  Tests exercise direct backend request tracking, sequence wrap, shared Input
  dispatch, reset admission, raw bus sends and import boundaries; the deleted
  package cannot be imported. Two tests for the removed tracker-registration
  API were retired, and a structural-removal test was added. Ruff, formatting
  and mypy checks passed. Necessary native workers and execution safeguards
  remain; no hardware fixture was opened and Output restrictions are unchanged.
- Lazy channel information passed 1,119 tests with 8 skipped and 94.85%
  coverage (92% required). Opening and adapter status read only adapter
  Feature reports; unavailable unused channels do not block opening.
  Tests cover fresh on-demand bus INFO, first-use validation, repeated raw
  transfers without redundant INFO reads, active-channel capability checks,
  reset fences and failure propagation. Wheel/sdist smoke, Ruff, formatting
  and mypy checks passed. No hardware fixture was opened.
- The adapter-report boundary correction passed 1,115 tests with 8 skipped
  and 94.83% coverage (92% required). Tests cover supplied OHBP report maps,
  opaque Feature bytes, adapter-owned report decoding, descriptor validation
  and refusal of raw writes that would bypass adapter authorization.
  Wheel/sdist smoke checks, Ruff, formatting and mypy passed.
- The OHBP public-facade correction passed 1,103 tests with 8 skipped and
  94.80% coverage (92% required). Tests verify that the six methods are
  implemented on the exported OHBP handle, descriptor/reassembly plumbing
  is not advertised there, and the opened higher-layer adapter uses that
  implementation. Full regression, wheel/sdist smoke, Ruff, formatting and
  mypy checks passed. Hardware restrictions remain unchanged.
- The opened-handle API refinement passed 1,101 tests with 8 skipped and
  94.80% coverage (92% required), including fixed-report operations,
  bytes-only sends, zero/one/multiple-candidate opening and explicit
  selection. Wheel/sdist smoke checks, Ruff, formatting and mypy passed.
  This does not establish hardware or cross-platform behavior.
- The codec-boundary cleanup passed 1,096 tests with 8 skipped and 94.72%
  coverage (92% required), including built wheel/sdist smoke checks. Ruff,
  formatting and mypy also passed. This is automated evidence, not hardware
  or cross-platform validation; the bundled backend's Output restrictions
  remain unchanged.
- On 2026-12-31, `cd host/python && python3 -m pytest -q` passed 1,055 tests
  and skipped 8. This is automated test evidence only, not hardware validation
  or complete conformance.
- Current-contract conformance is incomplete. The
  [current vectors](tests/vectors/) exercise codecs and fake-backed cases, not
  a complete host, device or integrated conformance profile. The separate
  historical corpus is not current-contract evidence.
- The in-process HIDAPI backend needs independent, named OS and binding
  validation of native-call responsiveness, teardown behavior, Output
  delivery and ordering, early Input, queue loss, timeouts, disconnect and
  late native completion. A binding that holds the GIL or crashes during
  import or teardown can stall or crash the host; passing fake-backed tests
  does not establish the platform behavior. Fragmented Output is unsupported,
  so those checks do not extend to multi-report requests.
- Hardware validation with current firmware remains incomplete for read and
  write transactions, partial results, scans, SPI selection, reset and
  recovery. Historical observations do not establish current-contract behavior.
  Electrical safety and external-select behavior need suitable physical
  fixtures and instrumentation.
- Suspend-inclusive timing, sleep/resume and selective-suspend behavior need
  validation on each supported OS and backend. Clock selection or a mocked
  clock alone does not establish real sleep behavior.
- Windows and macOS HID discovery, Feature reports, interrupt I/O and
  `GET_REPORT(Input)` behavior need real-device testing. Linux arm64 and
  different HIDAPI and kernel combinations also require separate checks.
- Cross-session physical-safety assurances and external-select coordinator
  behavior require board-specific validation, including a stalled callback,
  late cleanup, reset and disconnect. The bundled library retains cleanup in a
  future and blocks later work, but cannot identify physical board continuity
  from a path or matching identity alone.
- The compatibility facades and CLI need broader comparison against the
  specified third-party APIs and shared profile, including failure, partial
  progress and interrupted operations. Existing tests do not establish
  drop-in compatibility.

The test suite includes opt-in hardware tests; a skipped hardware test is not
evidence that a platform works or is unsupported.
