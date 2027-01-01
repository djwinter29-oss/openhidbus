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
| OHBP API and codecs | `ohbp/__init__.py` advertises `AdapterHandle`, `DeviceIdentity` and `SystemStatus`. `ohbp/handle.py` owns the six operations and report mapping; higher-layer `HidAdapter` implements its private I/O/lifetime hooks. Descriptor and framing helpers are no longer exported by the package facade. Pure common codecs and descriptor parsing remain separate implementation modules. Bus packages retain bus-specific request encoding and response interpretation. |
| Adapter control | The opened `HidAdapter` implements the OHBP `AdapterHandle` API. Adapter reads/writes hide their fixed report IDs; reset status has a purpose-specific read. Public sends accept command bytes and return correlated response bytes, without factories, verification callbacks or recovery flags. Typed bus execution remains private. Adapter writes use the existing authorized one-shot System Reset path; channel reset remains a bus API operation. `open_adapter()` selects the only candidate when no selector is supplied, refuses zero/multiple candidates, and accepts explicit selection. Bounded re-identification is retained. Fake-backed tests cover selection, refusal guards and response correlation; real USB removal/re-enumeration and physical recovery are not established. |
| Language API | Native I²C and SPI channels and bounded `smbus2`- and `spidev`-style facades. Unsupported operations are rejected rather than split or emulated. See the [API profiles](../api-profiles.md) for intentional differences. |
| Channel runtime | `adapter/runtime/` owns validated Identity and INFO admission, per-channel request tracking and framing, deadlines, failure reporting and recovery restrictions. The existing opened backend and helpers were moved out of OHBP without adding a manager. Channel access is enabled only when the backend proves Output/Input initiation ordering and a clean traffic boundary for the active session. The last-sent sequence is kept only in the active channel context and is not transferred between owners. Callers must separately ensure exclusive ownership; `bus_io=True` does not coordinate other processes or establish ownership. The bundled backend proves neither traffic guarantee, so channel requests are refused before sequence reservation or Output. |
| Backend | `HidApiBackend` owns the opened HID interface lifecycle and discovery handoff. HIDAPI is a required dependency and is imported and called in-process; Linux selects hidraw and other platforms select the HID binding. Native calls use bounded caller waits, but cannot be cancelled and are not process-isolated. The bundled backend declares both required channel-Output guarantees unavailable. Available HIDAPI bus type and interface metadata is inspected. |
| SPI selection | The native API accepts a caller-supplied external-select coordinator and supplies the selected line, active polarity and SPI mode. Verified attribution means the peer response was correlated, not that physical SPI activity has stopped; `INTERNAL` may remain physically active. Channel-close and session lifecycle events are reported. Cleanup runs as retained asynchronous work exposed through `external_select_cleanup`; later work is refused while it is pending or failed. The library treats successful cleanup as caller evidence that select is inactive and disarmed; it cannot observe physical pins. |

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
| High | Output safety | The bundled HIDAPI backend cannot prove Input/Output initiation ordering or a clean boundary that excludes old traffic for the active protocol session. Bus I/O is therefore rejected during open before channel requests can reserve a sequence or send Output. Fragmented Output also remains unsupported. A future backend must establish both safety guarantees before it can enable channel I/O. |
| High | External-select safety | The coordinator contract receives the requested SPI mode and must confirm inactive/disarmed state before its cleanup returns. The library cannot independently verify the board's physical select or clock state. Hardware-specific evidence and cross-session owner continuity remain necessary. |
| Medium | Suspend and USB endpoint evidence | HIDAPI exposes no endpoint descriptor, interface class/subclass/protocol or per-device suspend observer, and the implementation does not request a USB power hold. Explicitly reported non-USB bus types are rejected and available interface metadata is validated. The host uses one suspend-inclusive total-wait limit instead of claiming an active-time response deadline. Real endpoint layout, selective suspend and clock behavior still require OS/backend evidence. |

The external-select coordinator is caller-supplied: a caller must retain and
apply board-specific safety evidence across close, disconnect and session
change. A new session or an INFO snapshot alone does not show that selects
are disarmed or that earlier work cannot produce clocks. The API notifies the
coordinator of channel and session closure, but does not transfer or verify
board state across owners.

## Verification gaps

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
