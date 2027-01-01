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
| OHBP API and codecs | `ohbp/__init__.py` exports acquisition helpers, supported model/interface types and one concrete `Adapter`. CLI, wrappers, error annotations and root exports use this public boundary; native engines and wire plumbing remain internal. Backend/framing implementation and white-box tests may use internal helpers. The abstract handle/HID subclass pair is removed without aliases. The adapter directly owns report `0x01` identity, a metadata-derived name, report `0x02` reset, stateless I²C/SPI transactions and explicit controls. Bus interfaces/execution are consolidated in their channel modules. Immutable bindings and transport correlation, pending INFO checks, uncertainty fences and SPI cleanup remain; there are no mutable preparation caches. Wire codecs remain pure. |
| OHBP acquisition and adapter control | `_discovery.py` owns a process-local factory keyed by hardware selector, with per-device creation locks and one bounded deadline per acquisition. Repeated calls reuse the live object; closed objects are reopened. Failed acquisition is not cached, and failed/reset-fenced live objects are not automatically replaced. Reuse does not read Feature reports or establish connectivity. Explicit mode/wait-policy conflicts are rejected. `get_adapter()` retains first-match/absence semantics; `open_adapter()` and the CLI retain the single-candidate default. Reset authorization, exact wire bytes, one submission and unknown-outcome reporting are unchanged. |
| Language API | `SMBus` and `SpiDev` borrow the factory adapter or an explicitly supplied adapter. Closing or collecting a wrapper never closes shared hardware; standalone supplied channels remain wrapper-owned. Explicit adapter close/context exit affects all borrowers. There are no reference counts or leases. Wrappers retain preferences/result metadata, not preparation state; SPI opening only binds board/select safety. The CLI explicitly configures clocks/profile and passes expectations to transactions. Unsupported calls remain rejected. See the [API profiles](../api-profiles.md). |
| Channel execution | OHBP native channels own fresh INFO validation, explicit control confirmation, transaction-family checks and bus-specific recovery validation. Private `_transport.py` coordinates shared Input dispatch, framing, deadlines and uncertainty fences. Each `HidChannel` owns its request state and sequence. Channel access requires transport proof of Output/Input initiation ordering and a clean traffic boundary; sequence history is not transferred between owners. `bus_io=True` does not coordinate other processes or establish ownership. The bundled transport proves neither guarantee, so requests are refused before sequence reservation or Output. |
| HID transport | Top-level `backend.py`, `_channels.py` and `_hid_io.py` are removed without aliases. Their required behavior is consolidated in private `ohbp/_transport.py`, with `HidTransport` owning the connection and reset admission. Native waits, late cleanup and channel transaction state remain; this is not deletion of safety behavior. Acquisition and reset policy remain on their existing OHBP owners. HIDAPI is required and called in-process; Linux selects hidraw and other platforms select the HID binding. Native calls cannot be cancelled and are not process-isolated. Both required channel-Output guarantees remain unavailable. Available HIDAPI bus/interface metadata is inspected. |
| SPI selection | `spi_setup` accepts a caller-supplied external-select coordinator and supplies the selected line, active polarity and SPI mode. Verified attribution means the peer response was correlated, not that physical SPI activity has stopped; `INTERNAL` may remain physically active. Session lifecycle events are reported. Cleanup runs as retained asynchronous work exposed through `get_spi_cleanup`, including after close; later work is refused while pending or failed. The library treats successful cleanup as caller evidence that select is inactive and disarmed; it cannot observe physical pins. |

I²C execution now uses `Adapter` directly, one shared-channel binding
path and centralized INFO/control-outcome validation. Its redundant
clock-confirmed flag is removed: transactions check fresh INFO and use the
current rate only when it meets any supplied exact-rate expectation. Standalone clock
setters still send and verify their command. Clock uncertainty, failed-control
checks, required INFO checkpoints and one-transaction semantics remain.
SMBus handle-backed operations use the public bytes-or-exception `send` API.
Wrappers read capabilities through public INFO, bind through public setup and
fence malformed results through explicit adapter invalidation. They never obtain
native engines; independently supplied channel objects remain supported.

Adapter Feature decoding and reset models are consolidated in pure `_adapter.py`;
the separate `reports.py` and `reset.py` modules are removed without aliases.
I²C/SPI INFO and typed command codecs remain separate from execution. The private
raw-stream adapter sends, bus dispatchers and shared raw request wrapper are
removed: all transactions use the typed codec path. Native channels read public
adapter INFO directly, without forwarding read helpers. Injected-channel
interfaces describe only SMBus/SpiDev requirements, not native control APIs.
Raw Feature forwarding methods are removed from `Adapter`; decoded information
is its public read API, while white-box checks use internal Feature access.
Correlation, deadlines, explicit control confirmation, uncertainty fences and
SPI external-select cleanup remain unchanged.

Wire coding now has two private modules: `_frame.py` owns HID framing and
`_stream.py` owns message headers and all I²C/SPI command/response codecs.
Public wire-command constructors and the former `codec.py`, `i2c_commands.py`
and `spi_commands.py` modules are removed without aliases. Result and INFO
models remain supported. `Adapter.send` returns bytes for successful transfers
and raises `DeviceError` with status/progress/partial data for peer failures;
transport failures remain exceptions. It allocates sequences internally,
validates command/target/count fields and uses the existing typed execution
path. Clock/settings arguments are expectations, not configuration; controls
and authorized resets remain explicit. SpiDev keeps its receipt-aware
convenience on that same path to preserve the clock used by the exchange.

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

- The decoder and transport consolidation passed **1,108 tests with 8 skipped**
  and **94.50% coverage** (92% required), including wheel/sdist smoke checks.
  Ruff, formatting and mypy passed; Pylance reported no syntax errors in the
  transport or adapter. Structural checks reject imports of all three removed
  top-level plumbing modules and preserve the public OHBP consumer boundary.
  An AST comparison verified all 39 merged declarations after normalizing
  identifier migration and equivalent forward annotations, excluding only the
  two deliberately removed raw-stream declarations. No hardware was tested;
  bundled HIDAPI Output restrictions remain unchanged.
  The measured source scope (OHBP plus the former three top-level modules)
  decreased from 5,902 to 5,736 lines. The main retained complexity is private
  [`_transport.py`](src/openhidbus/ohbp/_transport.py) (2,110 lines: native waits,
  connection lifecycle, correlation and uncertainty handling), followed by
  [`spi_channel.py`](src/openhidbus/ohbp/spi_channel.py) (752 lines, including
  external-select coordination and cleanup). Module consolidation removes
  boundaries and duplicate paths, not these required behaviors.

Earlier results below retain their original provenance; descriptions of
earlier package ownership are historical, not the current layout.

- The public-consumer boundary passed 1,107 tests with 8 skipped and 94.47%
  coverage (92% required), including wheel/sdist smoke checks. CLI, wrappers,
  error annotations and root exports import OHBP APIs through its entry point.
  Structural tests reject submodule imports and private adapter access in
  consumers. Public-only adapter doubles verify wrapper transfers, probes,
  counted reads, preferences, malformed-result fencing and borrowed ownership.
  Standalone-channel failure handling retains its native invalidation callback.
  Ruff, formatting and mypy passed; Pylance checked facade/wrapper syntax and
  resolved the facade's explicit public exports. No hardware was tested;
  backend/framing plumbing and white-box tests retain intentional internal
  access, and bundled-backend Output restrictions remain.
- The single-adapter factory passed 1,102 tests with 8 skipped and 94.47%
  coverage (92% required), including wheel/sdist smoke checks. The exported
  concrete `Adapter` replaces the abstract/concrete pair without aliases.
  Report `0x01` metadata and its derived name belong directly to that object;
  reset retains exact wire validation, authorization and one-write semantics.
  Focused tests verify cached reuse without Feature reads or enumeration,
  closed-object reopening, distinct device selectors, concurrent cold calls
  producing one open, independent-device opening and acquisition-setting
  conflicts. Wrappers borrow the factory object and do not close shared
  hardware, including during finalization or failed channel opening.
  Ruff, formatting, mypy, Pylance syntax and the resolved constructor-signature
  check passed. Added local documentation links and whitespace were checked. No hardware was
  tested; the process-local registry does not establish cross-process
  ownership, connectivity or physical safety. Bus Output restrictions remain.
- Stateless transaction consolidation passed 1,096 tests with 8 skipped and
  94.55% coverage (92% required), including wheel/sdist smoke checks.
  Adapter implementation and handle are consolidated in `handle.py`; native
  I²C/SPI interfaces and execution share their respective channel modules.
  Three redundant implementation modules and mutable preparation caches are
  removed. Focused tests verify fresh INFO, Ready admission, explicit controls,
  exact I²C rate and SPI ceiling/settings checks, pending confirmation,
  uncertainty fencing, no replay and retained external-select cleanup.
  Two CLI regressions first demonstrated transactions accepting changed clocks
  after explicit configuration; the CLI now passes the requested expectations
  into its wrappers and reports earlier confirmed controls on later failure.
  Obsolete automatic-preparation and cached-state cases were retired, without
  lowering the coverage threshold. Ruff, formatting, mypy, Pylance syntax and
  resolved SPI/raw-helper signature checks passed; added local documentation
  links and whitespace were checked. No hardware fixture was opened, and the
  bundled backend's Output restrictions remain unchanged.
- SPI simplification passed 1,125 tests with 8 skipped and 94.59% coverage
  (92% required), including wheel/sdist smoke checks. Native SPI execution
  shrank from 926 to 879 lines; SpiDev already used one handle-backed transfer
  path and needed no further changes. The duplicated adapter interface and
  current-clock flag are removed; channel binding, settings comparisons,
  immutable INFO checks and control-failure classification are shared.
  A focused regression first demonstrated an unnecessary clock command for
  an explicitly requested rate equal to validated current INFO. Transfers now
  reuse that clock, while different ceilings and standalone setters retain
  their command/confirmation behavior. Tests also verify that pending INFO
  checks precede the next transfer and that INFO observers cannot hide
  settings drift during clock confirmation. External-select coordination,
  retained cleanup, transaction boundaries and uncertain-control restrictions
  remain tested. Ruff, formatting, mypy and Pylance syntax checks passed.
  No hardware fixture was opened.
- I²C simplification passed 1,123 tests with 8 skipped and 94.64% coverage
  (92% required), including wheel/sdist smoke checks. Native I²C execution
  shrank from 559 to 505 lines; together with SMBus, the two files shrank
  from 1,006 to 947 lines. The duplicated adapter interface, channel-binding
  code and clock-confirmed flag are removed. Matching validated clocks are
  reused without another clock command; standalone setters still execute
  explicitly. Focused tests verify current-rate reuse and that pending
  post-command INFO confirmation still precedes the next transfer.
  Transaction shapes, capabilities, partial progress, reset authorization
  and uncertain-clock restrictions remain tested. Ruff, formatting, mypy
  and Pylance syntax/signature checks passed. No hardware fixture was opened.
- Adapter simplification passed 1,121 tests with 8 skipped and 94.66%
  coverage (92% required), including wheel/sdist smoke checks. The adapter
  binding shrank from 470 to 115 lines; adapter plus discovery shrank from
  878 to 599 lines, rather than merely relocating the old framework.
  Global wrapper sharing, reference counting, reset polling and the automatic
  recovery API are removed. Tests for those retired flows were removed;
  focused cases verify independent wrapper ownership, supplied-handle reuse,
  one enumeration, no validation retry, cleanup-failure propagation and
  reset acceptance without rediscovery. Reset authorization, exact wire
  bytes, uncertainty, Output fencing and retained native cleanup remain
  tested. Ruff, formatting and mypy passed. No hardware fixture was opened;
  the opt-in reset test now checks submission only, not physical recovery.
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
