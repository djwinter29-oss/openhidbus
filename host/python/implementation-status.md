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
| Application and CLI | Read-only discovery and information, an explicitly confirmed adapter reset, and bounded I²C and SPI commands. The CLI uses the library and does not coordinate other processes. |
| Language API | Native I²C and SPI channels and bounded `smbus2`- and `spidev`-style facades. Unsupported operations are rejected rather than split or emulated. See the [API profiles](../api-profiles.md) for intentional differences. |
| Session and channels | Validated Identity and INFO, per-channel request tracking and framing, timeouts, failure reporting and recovery restrictions. END responses are attributed only after the native END invocation starts. Facades use explicitly unverified prior history and share a session when they open the same adapter. |
| Backend | HIDAPI is a required dependency. Native calls run in isolated owner processes; Linux selects hidraw and other platforms select the HID binding. A separate diagnostic handle is attempted when available. Output requests must fit in one report; fragmented Output is rejected before preparation because the backend has no established exactly-once ordering gate. Available HIDAPI bus type and interface metadata is inspected. |
| SPI selection | The native API accepts a caller-supplied external-select coordinator; the compatibility facade assumes no external selects. Cleanup runs as retained asynchronous work exposed through `external_select_cleanup`; later work is refused while it is pending or failed. Physical board safety remains the caller's responsibility. |

Verified prior history and a trusted same-session handover are optional
stronger guarantees, not prerequisites for ordinary bus access. The Python
facades do not transfer verified history. Unknown prior traffic can make even
a successful-looking response stale; the caller must prevent competing use
and honor applicable recovery boundaries.

## Implementation gaps

These are observed implementation limitations or gaps against the target,
not claims that the rest of the implementation is complete.

| Priority | Area | Gap and impact |
| --- | --- | --- |
| Medium | Suspend and USB endpoint evidence | HIDAPI exposes no endpoint descriptor, interface class/subclass/protocol or per-device suspend observer, and the implementation does not request a USB power hold. Explicitly reported non-USB bus types are rejected and available interface metadata is validated. The host uses one suspend-inclusive total-wait limit instead of claiming an active-time response deadline. Real endpoint layout, selective suspend and clock behavior still require OS/backend evidence. |

The external-select coordinator is caller-supplied: a caller must retain and
apply board-specific safety evidence across close, disconnect and session
change. A new session or an INFO snapshot alone does not show that selects
are disarmed or that earlier work cannot produce clocks. Session-close
notifications exist; the handling of an individual channel close and
cross-session owner continuity needs further review.

## Verification gaps

- Current-contract conformance is incomplete. The
  [current vectors](tests/vectors/) exercise codecs and fake-backed cases, not
  a complete host, device or integrated conformance profile. The separate
  historical corpus is not current-contract evidence.
- The process-isolated HIDAPI backend needs independent, named OS and binding
  validation of Output delivery and ordering, early Input, queue loss,
  timeouts, disconnect and late native completion. Passing fake-backed
  tests does not establish those properties. Fragmented Output is unsupported,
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
