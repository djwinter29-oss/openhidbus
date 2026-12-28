# Shared host architecture

This is an informative design for Python, .NET and Rust host libraries. They
can share responsibilities and observable behavior without sharing source code,
package names, or concurrency primitives. The
[protocol reference](../reference/openhidbus-protocol.md) defines the wire
contract; the [host reference](../reference/openhidbus-host.md) gives
implementation guidance.

This is a target architecture, not a claim that every language implements it or
that any backend has passed v1 or hardware conformance tests.

## Contents

- [Layers](#layers)
- [Host session and channel lifetime](#host-session-and-channel-lifetime)
- [Logical host APIs](#logical-host-apis)
- [Request and response flow](#request-and-response-flow)
- [Errors and recovery](#errors-and-recovery)
- [Host command-line tools](#host-command-line-tools)
- [Language bindings and evidence](#language-bindings-and-evidence)
- [Proposed language API mapping](#proposed-language-api-mapping)

## Layers

![Host layers connect applications through language APIs to adapter information, I2C and SPI channels, a shared host session and an existing HID library. The session handles request tracking and framing, and uses the HID library for channel data and Feature reports. A thin wrapper is optional. Pure codecs support these components. The OpenHIDBus adapter is the physical hardware.](../diagrams/host-architecture.svg)

| Layer | Responsibility |
| --- | --- |
| Application and CLI | Select the adapter and operation; present results. A CLI calls the library rather than implementing wire or bus behavior. |
| Language API | Expose idiomatic resource lifetime, operations and errors. Optional compatibility facades translate supported existing APIs without changing transaction semantics. |
| Adapter information | Expose validated Device Identity, System Reset status and I2C/SPI channel INFO snapshots through the shared host session. |
| I2C and SPI channels | Validate addresses, settings, capabilities and limits; prepare clocks and SPI settings; encode bus-specific commands and interpret results. |
| Host session | Manage the host-side connection to one OpenHIDBus interface. Discover and validate identity and channel INFO, coordinate interface ownership and track session changes. Serialize each channel, allocate sequences, frame and reassemble messages, route Input by channel, correlate responses and apply deadlines. |
| Codecs | Encode and validate reports, frames and command messages using explicit limits. Keep them independent of USB, OS handles, CLI and application policy. |
| HID library integration | Use an existing HID library to enumerate and open interfaces and transfer Feature and interrupt reports. Where needed, use a thin wrapper to normalize report-ID conventions and surface available I/O, disconnect and queue errors. It does not decide bus semantics or recovery policy. |

These are logical boundaries, not a required directory layout. Feature reads
use the HID library through the session; channel commands use the tracked data
stream. The term *backend* below means the selected HID library and any thin
integration wrapper, not a new HID driver. Each language can select an existing
library that supports the required operations; platform behavior must be
verified separately. Bus-specific codecs may live with their channel modules
provided they remain independent of HID and application code. For Python's
current module layout, see the [Python project](../../host/python/README.md).

The OpenHIDBus adapter is the physical USB hardware; the host session is its
host-side connection. Adapter information is a read-only interface alongside
the bus channels, not a new protocol channel. It uses the same host session
and validated state as the channel interfaces. Individual Feature reports are
snapshots taken at different times; an aggregate status view is not an atomic
snapshot of the whole adapter. Surface failed reads and do not present old data
as a fresh result. Information reads do not issue bus transactions or reset
the adapter.

## Host session and channel lifetime

![The host session sends Feature reads separately from channel Output. A shared Input reader identifies the channel and checks for an outstanding request before per-channel reassembly and response validation.](../diagrams/host-session.svg)

The diagram shows logical responsibilities and paths, not required modules.
Feature reads use the control path; channel Output and Input use interrupt
reports. The [host reference](../reference/openhidbus-host.md) describes the
detailed transport, concurrency and recovery rules.

- **Session connection** manages discovery, identity, interface ownership and
  lifetime. Feature reads validate identity, reset status and channel INFO
  without using the channel stream.
- **Per-channel state** owns the operation gate, sequence, outstanding request,
  response reassembly, confirmed settings and pending INFO checks. Register the
  request before sending Output; normally at most one request is outstanding
  on a channel. Independently tracked channels can progress concurrently
  subject to backend capacity; do not hold a session-wide state lock while
  waiting for one channel's response.
- **Input dispatch** uses a shared reader to identify the channel and check
  its outstanding request before buffering fragments. The channel then
  reassembles and validates the response, including sequence, command and
  target, before delivering the result. Follow the
  [failure rules](../reference/openhidbus-host.md#handling-failures) for late
  Input on a failed channel.
- **Shared session behavior** applies deadlines and handles failures. Notify
  each affected caller, preserve unknown completion and reliable progress, and
  attempt required INFO reads. The caller decides whether to continue or
  recover; there is no automatic replay or reset.

A backend I/O timeout ends one call, not necessarily the request. Keep the
adapter preparation limit, host response deadline, total wait limit and
backend I/O deadline distinct as described in
[sending requests](../reference/openhidbus-host.md#sending-requests). A
backend that cannot bound a native call must expose that limitation; the host
must not claim that its response deadline can interrupt that call.

### Opening and handover

Open revalidates the selected candidate, derives channel IDs from its validated
identity, and coordinates exclusive interface ownership. A session owns one
Input reader; its channel handles share the connection and per-channel state.
The backend reports whether the OS enforces exclusivity. A process-local lock
or caller declaration is not proof that other programs are excluded.

On session change or disconnect, invalidate the old session and its handles.
Closing one channel handle does not close the others. Follow the
[host reference](../reference/openhidbus-host.md#opening-an-adapter) for
discovery and the [protocol](../reference/openhidbus-protocol.md#usb-sessions)
for session changes and ownership.

For a verified handover, `prepare_handover(channels)` first establishes an
interface-wide admission barrier. Calls racing the barrier are either admitted
and tracked before it, or rejected with a handover-in-progress error. No new
channel operation or INFO read is admitted while handover is in progress.
Already admitted calls, their required INFO checks and Input dispatch continue
under their normal deadlines; they are not cancelled, replayed or replaced.
Use a bounded handover wait and expose any backend call that cannot be bounded.

After admitted calls resolve, capture history and freeze Output and INFO reads
atomically with admissions and state commits. The returned history includes
the information in the
[handover guidance](../reference/openhidbus-host.md#sharing-and-handover),
the verified SPI ceiling-to-rate association and physical-safety evidence for
selected SPI channels. On success, the session remains frozen until closed.
On failure, release the barrier unless the session is closing or invalid;
already admitted calls remain tracked. A session change or close racing the
capture prevents success. The caller coordinates transfer of ownership and
history without an intervening writer; the new owner revalidates identity and
fresh INFO and checks the history. The API does not prescribe how history is
transferred or make it trustworthy.

For a host-directed System Reset or USB reset, establish an interface-wide
admission barrier and continue tracking admitted work. Stop further Output,
including unsent fragments, before reset. Assess all affected SPI channels,
including unopened ones, and notify their owners as described in
[recovery](../reference/openhidbus-host.md#recovery). If safety cannot be
established, do not reset: release the barrier but keep unsafe channels
blocked. Notify owners of an externally initiated reset when detected and
re-establish safety before reuse. Neither handover nor recovery automatically
replays work.

## Logical host APIs

The following language-neutral signatures describe the proposed shared
OpenHIDBus-native capabilities, not implemented method names or a wire change.
They are not signatures from an existing library. The
[language API mapping](#proposed-language-api-mapping) distinguishes proposed
compatibility surfaces from OpenHIDBus extensions. Language bindings may use
idiomatic names, resource management and error types. All handles use the same
host session and validated per-channel state.

### Session and adapter information

```text
discover()                                    -> AdapterCandidates
open(candidate, ownership, history)           -> HostSession
session.prepare_handover(channels)            -> HandoverState
session.information()                         -> AdapterInformation
session.i2c(channel)                          -> I2cChannel
session.spi(channel, board_polarity_mask, selection_safety) -> SpiChannel
session.close()

information.identity()                        -> DeviceIdentity
information.read_system_status()              -> SystemStatus
information.read_i2c_info(channel)             -> I2cInfo
information.read_spi_info(channel)             -> SpiInfo
```

`ownership` and `history` select the access and handover policies described
[above](#opening-and-handover). Information calls return validated snapshots,
not proof that the stream is idle. Order INFO reads and state commits per
channel: an older or ambiguously ordered observation cannot overwrite a newer
confirmed state or satisfy a post-command check. Submit each such check after
the command response without blocking the shared Input reader.

Validate channel numbers against Device Identity. SPI handles share a trusted
board-wide polarity mask and require separate
[physical-safety evidence](../reference/openhidbus-host.md#spi-configuration);
unverified safety does not permit exchanges, configuration changes or resets.

### I2C channel

```text
i2c.read_info()                               -> I2cInfo
i2c.set_clock(rate_hz)                        -> ControlResult
i2c.transfer(address, write_data, read_length, rate_hz) -> BusResult
i2c.read_counted(address, write_data, rate_hz) -> BusResult
i2c.probe_write(address, rate_hz)             -> BusResult
i2c.probe_read(address, rate_hz)              -> BusResult
i2c.reset()                                   -> ControlResult
i2c.close()
```

`transfer` performs one write, read or combined transaction; empty transfers
are rejected, not converted into probes. Count-prefixed reads and explicit
probes require the corresponding capabilities. Validate addresses and limits
as specified by the [protocol](../reference/openhidbus-protocol.md#i²c-transfer).

Capture an exact I²C rate with each operation and hold the channel gate through
clock preparation, INFO and bus work. A standalone `set_clock` does not reserve
the rate. If preparation fails, preserve its result and send no bus operation.
Apply the [clock initialization rules](#i²c-api) to transfers and probes.

### SPI channel

```text
spi.read_info()                               -> SpiInfo
spi.set_clock(ceiling_hz)                     -> ControlResult
spi.set_config(configuration: SpiConfiguration) -> ControlResult
spi.set_external_select_coordinator(coordinator)
spi.exchange(request: SpiExchangeRequest)     -> BusResult
spi.reset()                                   -> ControlResult
spi.close()
```

```text
SpiConfiguration:
    board_polarity_mask, automatic_select_disabled, three_wire_enabled,
    post_transfer_delay_us, word_delay_us

SpiExchangeRequest:
    configuration: SpiConfiguration, clock_ceiling_hz,
    chip_select, mode, bit_order, select_active_high, duplex,
    write_data, read_length, fill
```

Capture the complete configuration and clock ceiling with each exchange.
Validate the request and trusted board-wide polarity mask before preparation;
reject a conflicting direct `set_config` as well. Hold the channel gate
through setting changes, their INFO checks and the exchange. A standalone
configuration call does not reserve settings for a later exchange. One call
is one exchange and, with automatic select, one select interval; full-duplex
write and read lengths need not match.

Reuse a confirmed SPI clock only for the same requested ceiling in the same
session with trusted history. Otherwise set the ceiling and check INFO again.
Invalidate the association after a session change, uncertain outcome, failed
check or loss of history. If preparation fails, send no exchange and preserve
the control result and INFO-check failure.

With automatic select disabled, an exchange also requires an external-select
coordinator supplied by the caller or backend. The logical coordinator contract
is:

```text
coordinator.prepare_exchange(request) -> selection and first-edge assurance
coordinator.finish_exchange(request, outcome) -> success or error
coordinator.notify(event)             -> success or error
outcome = not_executed(error) | peer_result(BusResult) | completion_unknown(error)
```

`prepare_exchange` provides the selection and first-edge assurances in the
[host reference](../reference/openhidbus-host.md#spi-configuration). Hold the
channel gate through `finish_exchange`, including cleanup after potentially
effective preparation or an uncertain result. Preserve the original outcome
and any cleanup failure; block reuse when safety cannot be confirmed.
`not_executed` describes the exchange, not physical effects of preparation.

The coordinator is shared by channel handles and notified of aborts, resets
and session changes, including before a requested reset. Serialize replacement
with channel operations; replace it only after the owner confirms the select is
inactive and disarmed with no pending rearm. Callbacks must not block the Input
reader or wait for operations on their owning session; reject direct
same-session re-entry and expose unbounded waits. A binding unable to provide
the required coordination must reject external-select exchanges.

### Results and shared rules

```text
BusResult:
    status, write_count (known count or unknown), read_count, data
ControlResult:
    status, accepted_values (when applicable), info_check
info_check:
    not_required | verified(snapshot) | failed(error)
```

`BusResult` preserves peer status and reliable progress; unknown write progress
is distinct from zero. Count-prefixed data includes Count. A lost response
reports unknown completion rather than a fabricated result.

`ControlResult` preserves the command result and its required INFO check,
including failure. A binding may raise an error containing both. Retain pending
checks while the session remains active; never resend a successful command.
Follow the [host reference](../reference/openhidbus-host.md#handling-failures)
for reconciliation and recovery. No operation is silently split or replayed.

## Request and response flow

The library validates the operation, holds its channel gate through preparation
and bus work, and registers the request before Output. A shared Input reader
routes responses to per-channel trackers; independent channels may progress
concurrently. Successful control results include their required INFO check.

The host reference defines
[sending requests](../reference/openhidbus-host.md#sending-requests) and
[reading results](../reference/openhidbus-host.md#reading-results), including
fragment ordering, response attribution and deadlines. The API preserves I2C
and SPI transaction boundaries; it does not split, retry or substitute
operations to fit a backend.

## Errors and recovery

Expose local validation, peer errors, transport failures and unknown completion
as distinct outcomes. Preserve reliable progress and any INFO or cleanup
failure alongside the original result. Resolve each request once even when
response, deadline and close race; notify every channel affected by a shared
failure. The library never automatically replays, resets or reboots.

Follow the host reference for
[failure handling](../reference/openhidbus-host.md#handling-failures) and
[recovery](../reference/openhidbus-host.md#recovery), including pending
checks, uncertain traffic and board-wide reset safety.

### Close and interruption

The shared architecture does not require a cancellation API or cancellable
native HID calls. Closing a channel handle prevents new calls through that
handle and waits for calls already admitted through it to reach their normal
result or an error. Each original caller receives that outcome; close does not
replace it. Calls racing with close are either admitted and tracked, or
rejected as closed. Other handles and channels remain usable, subject to the
same per-channel gate. A backend with an unbounded native call can make close
unbounded; expose that limitation rather than claiming a deadline can interrupt
it.

When the host session is closed or a caller is interrupted, do not imply that
submitted I/O was rolled back: retain a pending request until it resolves or
its deadline if the session remains open. If the session ends without a
committed response, report unknown completion to the affected caller. A
committed response remains known even if a later
INFO check or external-select cleanup cannot complete; report that separate
failure as well. Session close prevents new calls and invalidates channel
handles. Do not silently release the channel for a replacement while still
awaiting that request's response.
After a transport failure, only caller-directed continuation may proceed under
the uncertainty described above.

## Host command-line tools

The [Python CLI](../../host/python/README.md) implements a bounded set of I²C
and SPI commands and read-only `device info` on Linux. Other frontends and the
shared profile below are proposed.

Current Python does not verify earlier session history or coordinate other
processes. Its explicit USB reset does not assess external SPI selects; the
caller must assess every affected channel before reset. Its default SPI
polarity mask is zero and may be applied through `SET_CONFIG`, potentially
selecting another peripheral. Verify the whole board mask before use.

### Boundary

Each CLI calls its language library rather than implementing protocol or bus
behavior itself. Python is the reference frontend. Future frontends must match
the shared syntax, output, exit behavior and safety rules; platform-specific
diagnostic details may vary.

### Shared command syntax

The proposed Python, .NET and Rust front ends use the same `ohbp` command
names and supported syntax below. Python is the initial implementation; the
other front ends and full conformance to this shared profile remain proposed.
The syntax follows the supported parts of
[`i2cget`](https://manpages.debian.org/trixie/i2c-tools/i2cget.8.en.html),
[`i2cset`](https://manpages.debian.org/trixie/i2c-tools/i2cset.8.en.html),
[`i2ctransfer`](https://manpages.debian.org/trixie/i2c-tools/i2ctransfer.8.en.html)
and
[`i2cdetect`](https://manpages.debian.org/trixie/i2c-tools/i2cdetect.8.en.html)
from i2c-tools 4.4, and the Linux
[`spidev_test` utility](https://github.com/torvalds/linux/blob/v6.12/tools/spi/spidev_test.c).
These are references for a bounded profile, not a claim of drop-in
compatibility. Brackets below mean optional arguments; `...` means one or more
repeated values.

```text
ohbp device info [--device SELECTOR]
ohbp device list                                      # proposed

ohbp i2cget [--reset-usb-on-start] [I2C-OPTIONS]
            I2CBUS CHIP [DATA [MODE [LENGTH]]]
ohbp i2cset [--reset-usb-on-start] [I2C-OPTIONS]
            I2CBUS CHIP DATA [VALUE ...] [MODE]
ohbp i2ctransfer [--reset-usb-on-start] [I2C-OPTIONS]
                 I2CBUS DESC [DATA ...] [DESC]
ohbp i2cdetect [--reset-usb-on-start] [I2C-OPTIONS] [--probe-mode write|read]
               [--start-address ADDRESS] [--end-address ADDRESS] I2CBUS

ohbp spidev_test [--reset-usb-on-start] [SPI-OPTIONS] --channel CHANNEL --cs SELECT
                  -s HZ -p PAYLOAD
```

`I2C-OPTIONS` stands for `COMMON-OPTIONS [-y] [--i2c-rate-hz HZ]`.
`SPI-OPTIONS` stands for `COMMON-OPTIONS [-D SELECTOR]`
`[--spi-cs-polarity-mask MASK] [--mode MODE | [-H] [-O]]`
`[-L] [-C] [-b BITS] [-d US] [-w US] [-v]`. `COMMON-OPTIONS` is:

```text
[--device SELECTOR] [--config FILE]
[--ownership os-exclusive|caller-coordinated] [--history verified|unverified]
[--no-external-selects CHANNEL]...
```

`--config`, `--ownership`, `--history`, `--no-external-selects` and
`--i2c-rate-hz` are proposed, not implemented in Python. Put options before
positional operands, after the subcommand; `-h` displays help without bus
access. See the [Python README](../../host/python/README.md) for current flags.

| Syntax | Shared profile |
| --- | --- |
| I²C selector and confirmation | `I2CBUS` is an OHBP I²C channel number, not a Linux bus number or name. I²C commands request confirmation unless `-y` is supplied. |
| `i2cget` | With no `DATA`, read one byte. With `DATA`, modes `b`, `w` and `i` read a byte, word or fixed-length I²C block; `b` is the default. `LENGTH` applies only to `i`, defaults to 32 and is limited to 1–32 bytes. |
| `i2cset` | `DATA` without values writes one byte (`c`). With values, `b` is the default; `b` and `w` take one value, and `i` takes 1–32 bytes. Words use SMBus little-endian order. |
| `i2ctransfer` | A descriptor is `rLENGTH[@CHIP]` or `wLENGTH[@CHIP]`, with a positive decimal length. The first descriptor supplies `CHIP`; a following descriptor may reuse it. Supply exactly `LENGTH` explicit bytes after a write descriptor. Support one read, one write, or one write followed by one read to the same address; the pair is one combined transaction. |
| `i2cdetect` | Scan `0x08`–`0x77` by default, using write-direction probes. The OpenHIDBus range and probe-mode options select a narrower range or read-direction probes; they do not enable reserved addresses or substitute a different probe. |
| `spidev_test` | `--channel`, `--cs`, speed and payload are required. Speed is a ceiling in Hz. `-p` accepts literal text and `\xHH` byte escapes. Mode defaults to 0; `-H` sets CPHA and `-O` sets CPOL. `--mode` cannot be combined with either. `-L` requests least-significant-bit first; `-C` expects an active-high select and must agree with the board mask. Only 8-bit words and zero delays are supported. |

`CHIP` and scan bounds are seven-bit addresses in `0x08`–`0x77`.
`DATA` is an 8-bit register or short-write byte; numeric operands accept
decimal or `0x`-prefixed hexadecimal. Transfer lengths and SPI payloads must
also fit advertised channel limits. Unsupported modes, flags and message
sequences fail before bus activity rather than being approximated, split or
retried. In particular, Linux `-f`, `-a`, PEC, arbitrary I²C message lists,
SPI file I/O, automatic test patterns and nonzero SPI delays are outside this
profile. The upstream `i2cdetect` positional range and `-q` / `-r` switches
are not aliases for the OpenHIDBus scan options.

`--device` selects an OHBP interface (`path:<hex>` in current Python), not a
Linux device node; `-D` is its SPI alias. `--channel` and `--cs` select the
SPI channel and select line. Scan direction and bounds are explicit;
read-direction probes can leave the bus stuck. The optional
`--reset-usb-on-start` on I²C and SPI commands requests an adapter-wide USB
reset; current Python supports it only on Linux. Device discovery remains
read-only and does not accept this option.

#### Proposed CLI configuration

The target accepts options, an explicitly named JSON file, or both; it does not
search for a default file. It requires `version: 1` and uses `device`,
`ownership`, `history`, `i2c[CHANNEL].rate_hz`,
`spi[CHANNEL].polarity_mask` and `spi[CHANNEL].external_selects`. Channel
keys are canonical decimal `0`–`15`; board data requires a device selector.
Rates and masks are integers; the only external-select declaration is `none`.

CLI rate, ownership and history override file values; device selectors and
SPI masks must agree. Reject invalid or duplicate keys, repeated scalar
options, unadvertised channels, and missing, conflicting or already-unverifiable
requirements before Output or reset. Ownership and history are required for
bus work; I²C also needs a rate, and SPI needs the board-wide mask and
physical-safety assurance. `verified` requires evidence, not just a flag or
file value.

A reset requires explicit intent and safety assurance for every SPI channel,
including unopened channels. A `none` declaration covers only its channel;
otherwise a trusted owner or backend must provide assurance. A safe explicit
reset may help establish verified history, but old host-buffered traffic must
also be excluded. There is no implicit reset or retry. This configuration
interface is not yet implemented by the current Python CLI.

#### SPI payload bytes

The target interprets `-p` as Unicode text: encode literal characters as
UTF-8 without normalization, and replace each `\xHH` with the single byte
given by its two hexadecimal digits. Other backslashes are literal; an
incomplete or non-hexadecimal `\x` escape, an unencodable argument, or an
empty payload is a parser error before bus access. Escapes may represent any
byte, including `\x00` and bytes that are not valid UTF-8. For example, the
literal `A` followed by U+00E9 and `\xff` produces `41 c3 a9 ff`. Quote
payloads to prevent shell interpretation.

This is a proposed portable contract. Current Python uses the platform
filesystem encoding for literal text, so non-ASCII bytes can differ; byte
escapes avoid that dependency. Do not claim existing cross-platform UTF-8
compatibility until the implementation and tests are updated.

#### Shared output and exit behavior

Frontends use the same output and exit behavior. Print requested read
data to stdout and diagnostics to stderr. Scan results distinguish ACK, NACK
(`--`) and unconfirmed addresses (`??`); an interrupted probe may have
executed. `device info` and the proposed `device list` report adapter and
channel information without probing peripherals.

The target exits 0 on success, 2 on parser errors and 1 on other failures.
Diagnostics distinguish peer errors, transport failures and unknown completion,
preserving known status and progress. Do not log addresses or payloads by
default; explicit read results and verbose SPI output are caller-requested.
See the [Python README](../../host/python/README.md) for current output.
Exact cross-language formatting for proposed commands and error cases remains
to be specified and tested.

### Examples and discovery

These use current Python syntax; target frontends also need the proposed
configuration above.

```sh
ohbp i2cdetect -y --start-address 0x50 --end-address 0x57 0
ohbp spidev_test --channel 0 --cs 0 --spi-cs-polarity-mask 0x00 \
  --mode 0 -s 1000000 -p '\x9f\x00'
```

The SPI example assumes a board verified to have only active-low selects.
Scan only buses whose peripherals tolerate the chosen probe. Only ADDRESS_NACK
means no response; other errors stop the scan.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](../../host/python/README.md) contains a pre-alpha library, direct HID support and fake-backed tests. It is not a drop-in replacement. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](../../host/dotnet/README.md) contains an early codec targeting historical vectors; HID and bus APIs are planned. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](../../host/rust/README.md) is a plan, not a published host implementation. |

Use the same protocol scenarios and independently reviewed v1 vectors for each
implementation, with fake backends for framing, concurrency, error, close and
interruption paths. Separately test each OS/backend combination and hardware
fixture. The [v1 conformance plan](../reference/openhidbus-conformance.md) is
not itself execution evidence; the existing
[historical corpus](../../tests/conformance/README.md) does not establish v1
conformance. Record what was actually tested and do not infer cross-language,
OS or hardware compatibility from another implementation's results.

### Backend capability and evidence

These are current documentation and investigation targets, not v1 pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery and INFO decoding exist; complete report-descriptor validation is not established | External ownership coordination is required; synchronous native calls may be unbounded | Not established for the current direct path |
| Python HIDAPI on Windows or macOS | Direct bus access is unverified | Exclusivity and wait behavior are unverified | Unverified |
| .NET and Rust host backends | Planned; no backend behavior established | Unverified | Unverified |

For each claimed combination, record tests for report ID and length
normalization, interrupt versus Feature I/O, descriptor or OS-parsed
capabilities, exclusivity, native-call deadlines, suspend timing, queue
capacity and loss reporting, and disconnect/reconnect with buffered traffic.
Include the fixture, versions, outcomes and omissions; do not promote a fake
or one OS result to hardware or cross-platform evidence. See the
[Python backend status](../../host/python/README.md#hidapi-backend-status)
and [conformance evidence levels](../../tests/conformance/README.md#evidence-levels).

For the target architecture, missing mandatory report-layout evidence prevents
Output; OS-parsed capabilities may establish it where the raw descriptor is
unavailable. If exclusivity is not enforced, require caller-coordinated
ownership. Follow the [deadline and queue guidance](../reference/openhidbus-host.md#sending-requests)
when suspend timing, native waits or capacity are unavailable; do not promise
losslessness or an interruptible deadline without evidence.

### Design verification scenarios

The following are proposed host-level checks, not a record of executed tests:

| Area | Proposed checks |
| --- | --- |
| Session and handover | Exercise ambiguous selection, shared handles, INFO ordering and races between admission, handover, close and session change. Verify the frozen history, ownership requirements and failed-handover cleanup. |
| Channel settings | Interleave handles with different I²C rates and SPI settings. Check clock initialization, shared polarity, ceiling reuse and failure before dependent bus work. |
| External selection | Test direct and hardware-coordinated selection, callback re-entry, process loss, cleanup failure and later loss of safety assurance. Include uncertain completion and `INTERNAL` with clocks still running. |
| Request lifecycle | Race Input, END handoff, write completion, timeout and close. Include stale END, late control responses, independent-channel failures and shared queue loss; preserve outcomes and delivery evidence separately. |
| Recovery | Test explicit resets, including `RESOURCE_BUSY`, and both adapter-wide reset kinds with unopened SPI channels, unavailable owners and unsafe cleanup. |
| API mapping and results | Test routes, capability failures, transaction boundaries, partial progress and failed INFO checks. Compare the supported compatibility APIs against their pinned upstream versions. |
| CLI contract | Test configuration precedence and errors, explicit reset, UTF-8 and escaped payloads, output streams, partial scans and exit classes across frontends. |

These are proposed checks, not evidence that the API or CLI profile is
implemented.

Use the [transport](../reference/openhidbus-conformance.md#transport),
[request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle),
[SPI](../reference/openhidbus-conformance.md#spi), and
[ownership](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)
scenarios alongside these host API checks. Record actual backend and hardware
evidence separately.

## Proposed language API mapping

The following API profiles are proposals, not claims of implemented drop-in
compatibility. They have not been fully reviewed against the current protocol.
The protocol and host references govern any conflict, including recovery and
wire behavior. MUST in these profiles describes the proposed library contract,
not an additional wire requirement.

Each profile distinguishes the **upstream-compatible subset**, proposed
**OpenHIDBus extensions** and **limits or differences**. Compatibility is a
test target, not a claim that every upstream API or behavior is supported.
Session, ownership, history, board-safety and detailed result handling are
OpenHIDBus-specific facilities, not additions to the upstream libraries.

### Python compatibility goal

The proposed compatibility distribution provides `smbus2` and `spidev` import
names so supported applications can run without source changes. The test
targets are `smbus2` 0.6.1 and `spidev` 3.8, not evidence of compatibility.
Unsupported calls fail explicitly without bus activity.

Constructor arguments are logical selectors resolved by a configured route,
not necessarily Linux device nodes. Routes supply the adapter and channel,
I²C rate or SPI board polarity and physical-safety evidence, plus ownership
and history policy. Ambiguous or incomplete routes fail before Output.
Package coexistence and the route format remain to be designed.

### I²C API

All handles on a channel share one session, lock and verified clock
cache, as [channel preparation](../reference/openhidbus-host.md#preparing-a-channel)
requires. Request the frequency in Hz exactly; a frequency outside 1 Hz to
1 MHz fails locally. Each handle supplies its requested rate; the session serializes clock
changes with their dependent transactions. The caller must select rates
suitable for the devices on the bus. Track whether a clock command succeeded
in the current session independently of the numeric cached rate. When the
channel is eligible and the caller has chosen to proceed, set the requested
rate if the channel is in state 3, trusted current-session clock history is
unavailable, or the verified rate differs. This includes state 3 when its
startup `clock_hz` already equals the requested rate. Check INFO after the
command before the transfer. Discard current-session clock evidence after a
session change or loss of trusted history. Do not send a clock command to an
inhibited or resetting channel merely to establish history. Reusing the cache
does not prove that earlier traffic is absent or the channel is idle.

Reject empty reads, writes and empty phases of combined APIs locally rather than
turning them into probes or different transactions. Only an explicit probe
API, such as `write_quick`, may submit two zero lengths, and only when
feature bit 2 is advertised. An ADDRESS_NACK from a probe means no target
acknowledged the address; it is a normal result, not a channel fault.

#### Python: `smbus2`

**Upstream-compatible subset:** The proposed `smbus2.SMBus` and `i2c_msg`
facade follows the
[`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html)
(latest documentation, not necessarily the pinned version). It covers byte,
word and fixed-length block reads/writes, capability-gated `write_quick` and
`read_block_data`, and `i2c_rdwr` with one read, one write, or one write
followed by one read to the same address. Word data is little-endian.

**OpenHIDBus extensions:** `read_quick` performs a read-direction probe.
`SMBusBlockLengthError` carries Count and returned data when a count-prefixed
block exceeds 32 bytes. Neither is an upstream `smbus2` API.

**Limits and differences:** Count-prefixed block reads remove Count on success.
`force=True`, PEC, arbitrary message lists and unsupported SMBus operations
fail rather than changing transaction semantics. Routing and board/session
configuration are OpenHIDBus-specific.

#### C# / .NET: `System.Device.I2c`

**Upstream-compatible subset:** The proposed binding returns a
[`System.Device.I2c.I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice).
`WriteRead` maps to one combined transaction, and the standard API remains
synchronous.

**OpenHIDBus extensions:** `OpenHidBusI2c.Open(settings, frequencyHz)` is a
proposed factory, not a `System.Device` method. It supplies the rate absent
from `I2cConnectionSettings`. Separate OHBP-specific asynchronous methods may
be added.

**Limits and differences:** Adapter routing, capabilities and transaction
limits are OpenHIDBus-specific; unsupported operations fail explicitly.

#### Rust: OpenHIDBus-native API

**OpenHIDBus-native API:** The proposed API selects an adapter and channel
explicitly and exposes typed address/rate settings plus `read`, `write` and
`write_read`. The names resemble
[`embedded-hal` I²C methods](https://docs.rs/embedded-hal/1.0.0/embedded_hal/i2c/trait.I2c.html),
but the native API is not the trait. `write_read` is one combined transaction.
Handles use `Result` to distinguish validation, peer and transport errors.
Host I/O requires `std`; the protocol codec may use `no_std`.

### SPI API

#### Python: `spidev`

**Upstream-compatible subset:** The proposed `spidev.SpiDev` facade targets the
[`spidev` 3.8 API](https://github.com/doceme/py-spidev/blob/v3.8/README.md).
It supports advertised modes and bit order, eight-bit words and trusted
chip-select polarity. `max_speed_hz` is a ceiling; a nonzero per-transfer
speed overrides it for that call only. `xfer2` and in-limit `xfer3` each use
one exchange. The target `xfer2` mutates
and returns a list input; a tuple input yields a new tuple. `xfer3` returns a
new tuple without mutation. These details need testing against the pinned
version. `readbytes` and `writebytes` use one exchange.

**OpenHIDBus extensions:** Routing and board-wide polarity and safety
configuration are supplied separately from the `spidev` API.

**Limits and differences:** `xfer`, nonzero delays and oversized transfers
fail without bus activity rather than being split. The Python and .NET
profiles use automatic select, four-wire mode and zero configured delays.

#### C# / .NET: `System.Device.Spi`

**Upstream-compatible subset:** The proposed binding returns a
[`System.Device.Spi.SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice).
Each read, write or full-duplex transfer uses one select interval.

**OpenHIDBus extensions:** `OpenHidBusSpi.Open(settings, boardPolarityMask)`
is a proposed factory, not a `System.Device` method. It uses the trusted
board-wide mask, not a polarity inferred from one device.

**Limits and differences:** Unsupported widths, unequal full-duplex buffers
and over-limit transfers fail.

#### Rust: OpenHIDBus-native API

**OpenHIDBus-native API:** The proposed API uses typed SPI settings, a trusted
channel-wide polarity mask and explicit read/write buffers. `transfer`,
`transfer_in_place`, `read` and `write` each preserve one select interval;
full-duplex buffers must match. These names resemble
[`embedded-hal` SPI methods](https://docs.rs/embedded-hal/1.0.0/embedded_hal/spi/trait.SpiDevice.html)
but do not make the native API an `embedded-hal` implementation.

**Optional upstream adapters:** Proposed
[`embedded-hal` 1.0 adapters](https://docs.rs/embedded-hal/1.0.0/embedded_hal/)
for I²C and SPI preserve the respective trait transaction boundaries.

**Limits and differences:** Adjacent I²C operations of the same kind may be
combined into a read, write or capability-gated write-read; read-then-write,
other unsupported sequences and empty buffers fail without bus access.

### Upstream API references

* [`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html) (latest documentation)
* [py-spidev 3.8 API documentation](https://github.com/doceme/py-spidev/blob/v3.8/README.md)
* [`.NET I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice)
* [`.NET SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice)
* [`embedded-hal` 1.0 API](https://docs.rs/embedded-hal/1.0.0/embedded_hal/) (optional adapter target, not the native API)
