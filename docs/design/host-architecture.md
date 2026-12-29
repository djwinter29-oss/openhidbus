# Host architecture

This is a target design for Python, .NET and Rust host libraries. Shared
responsibilities and behavior do not require shared source code, package names
or concurrency primitives. The [protocol reference](../reference/openhidbus-protocol.md)
defines the wire contract; the [host reference](../reference/openhidbus-host.md)
provides implementation guidance. The
[shared design](architecture.md#shared-hid-and-message-stream-design) describes
the HID and message-stream boundaries used on both sides.

The target is not a claim that every language implements it or that a backend
has passed protocol or hardware conformance tests.

## Contents

- [Layers](#layers)
- [Host session and channel lifetime](#host-session-and-channel-lifetime)
  - [Request and response flow](#request-and-response-flow)
  - [Opening and ownership](#opening-and-ownership)
- [Normal operation and recovery guidance](#normal-operation-and-recovery-guidance)
- [Errors and recovery](#errors-and-recovery)
- [Logical host APIs](#logical-host-apis)
- [Host command-line tools](#host-command-line-tools)
- [Language bindings and evidence](#language-bindings-and-evidence)
- [Proposed language API mapping](#proposed-language-api-mapping)
- [Design verification scenarios](#design-verification-scenarios)

## Layers

![Host layers connect applications through language APIs to adapter information, I2C and SPI channels, a shared host session and a HID or direct USB backend. The session handles request tracking and framing; the backend carries Feature and interrupt reports. A thin wrapper is optional. Pure codecs support these components. The OpenHIDBus adapter is the physical hardware.](../diagrams/host-architecture.svg)

| Layer | Responsibility |
| --- | --- |
| Application and CLI | Select the adapter and operation and present results; the CLI calls the library. |
| Language API | Expose idiomatic lifetimes, operations and errors; optional compatibility facades preserve transaction semantics. |
| Adapter information | Expose validated Identity, System Reset status and I²C/SPI INFO snapshots through the session. |
| I²C and SPI channels | Validate addresses, settings, capabilities and limits; prepare settings, encode commands and interpret results. |
| Host session | Manage one interface, discovery and session changes; serialize channels, allocate sequences, frame and route messages, correlate responses and apply deadlines. |
| Codecs | Encode and validate reports, frames and messages independently of USB, OS handles, CLI and application policy. |
| Backend integration | Use an existing HID library or direct USB library for discovery and Feature and interrupt I/O. An optional thin wrapper normalizes report IDs and surfaces available I/O, disconnect and queue errors, without deciding bus or recovery policy. |

These are logical boundaries, not a required directory layout. *Backend* means
the selected HID or direct USB library and any thin wrapper, not a new driver;
verify each platform separately. Both paths use control transfers for Feature
reports and interrupt endpoints for channel traffic; neither substitutes
control-endpoint Input or Output for that traffic. The required
`GET_REPORT(Input)` stall departs from HID 1.11; check its effect on each
OS/backend combination rather than claiming general HID class compliance. Bus
codecs may live with channel modules if independent of the backend and
application code. For the current Python implementation and targets, see the
[Python project](../../host/python/README.md) and its
[architecture](../../host/python/architecture.md).

Adapter information is read-only and shares the host session and validated
state with the bus channels; it is not a protocol channel. Feature reports are
individual snapshots, not an atomic adapter-wide view. Surface failed reads
instead of presenting stale data as fresh. Information reads do not start bus
transactions or reset the adapter.

## Host session and channel lifetime

![The host session sends Feature reads separately from channel Output. A shared Input reader checks the channel, outstanding request and END handoff before reassembly. A validated response remains provisional until the END submission and delivery evidence are reconciled.](../diagrams/host-architecture-session.svg)

### Request and response flow

Feature reads use the control path; channel Output and Input use interrupt
reports. The [host reference](../reference/openhidbus-host.md) details
[sending requests](../reference/openhidbus-host.md#sending-requests),
[reading results](../reference/openhidbus-host.md#reading-results) and
[handling failures](../reference/openhidbus-host.md#handling-failures).

Each channel owns its operation gate, sequence, outstanding request, response
assembly, confirmed settings and pending INFO checks. Hold the gate through
preparation and bus work, and register the request before Output; normally at
most one request is outstanding per channel. Independent channels can progress
concurrently within backend capacity; do not hold a session-wide state lock
while waiting for a channel response.

The shared Input reader identifies the channel and checks for an outstanding
request and begun END handoff before buffering fragments. Input before that
handoff is a transport failure, not proof of non-execution. The channel
reassembles and validates the response, including sequence, command and
target, but keeps it provisional until the END submission has a terminal
result and its delivery evidence is reconciled. If the deadline expires first,
report unknown completion rather than a committed result. Attempt required INFO
checks, notify affected callers and preserve reliable progress. The caller
decides whether to continue or recover within the applicable restrictions.
Do not split, retry or substitute operations to fit a backend.

If a provisional `OK` for a clock, channel reset or SPI configuration could
belong to the request, retain it and the unresolved delivery evidence in the
channel state and block further channel requests. Still attempt the INFO read
required after transport failure. If later evidence attributes the response
to the command in the same session, perform its post-command INFO check after
attribution; if attribution is excluded, discard the candidate. Do not change
the outcome already reported to the caller. If attribution remains unresolved,
leave the channel unused or establish a new session and exclude old traffic.
Caller acceptance of uncertainty cannot waive the possible pending check.

A backend I/O timeout ends one call, not necessarily the request. Keep the
adapter preparation limit, host response deadline, total wait limit and
backend I/O deadline distinct as described in
[sending requests](../reference/openhidbus-host.md#sending-requests). A
backend that cannot bound a native call must expose that limitation; the host
must not claim that its response deadline can interrupt that call.

### Opening and ownership

Open revalidates the candidate, derives channel IDs from validated identity and
creates one host session and Input reader per adapter, shared by its handles.
The user must prevent other software, including WebHID clients, from accessing
the interface: competing access can disrupt traffic or leave outcomes
uncertain. OS permissions or exclusive open may help, but are platform
dependent. A process-local lock or declaration cannot exclude other programs;
no host library provides a broker. Rust's experimental in-process handover
token neither coordinates ownership nor proves old traffic is absent.

Invalidate the session and its handles on session change or disconnect;
closing one channel handle leaves the others open. Opening does not necessarily
start a new USB session or exclude earlier traffic, and a matching session ID
does not prove synchronization. The caller must explicitly decide how to handle
unknown history. See [discovery](../reference/openhidbus-host.md#opening-an-adapter),
[recovery](../reference/openhidbus-host.md#recovery) and
[USB sessions](../reference/openhidbus-protocol.md#usb-sessions).

For a host-directed System Reset or USB reset, establish an interface-wide
admission barrier and continue tracking admitted work. Stop further Output,
including unsent fragments, before reset. Assess all affected SPI channels,
including unopened ones, and notify their owners as described in
[recovery](../reference/openhidbus-host.md#recovery). If safety cannot be
established, do not reset: release the barrier but keep unsafe channels
blocked. Notify owners of an externally initiated reset when detected and
re-establish safety before reuse. Recovery never automatically replays work.

## Normal operation and recovery guidance

This project-wide policy applies to host libraries, applications and CLI
frontends. It is a design target; the language-specific documents identify
what is currently implemented.

- Use validated current INFO, state, capabilities and settings for each
  operation. If the caller does not request a change, retain the current I²C
  clock and SPI clock and configuration rather than restoring a remembered or
  startup setting. On a ready channel, do not send a clock command solely
  because this host has no local clock history. Honor explicit settings and
  limits subject to capability and safety checks. Prepare and confirm the clock
  when the protocol requires it, including state 3, even if the numeric clock
  is unchanged.
- A valid current setting that differs from an earlier value is not by itself
  a bus fault or a reason to warn or reset. Do not emit routine per-command
  history-difference warnings. Still invalidate cached preparation and enforce
  session, capability, ownership and recovery checks when required; do not
  suppress an actual session change, error or unsafe condition.
- When a bus operation fails, preserve its status, reliable progress and any
  unknown completion for the caller. Applications and CLIs must explain the
  failure and suggest an appropriate operator action. For an inhibited
  channel or persistent fault, explain whether the user can consider a reset
  at the recovery boundary allowed by the host reference, after assessing the
  affected hardware. If reset is unsafe or unsupported, report that limitation
  and leave the affected channel blocked as required. A scan NACK or temporary
  resource contention does not by itself call for a reset.

Never reset automatically or automatically replay a potentially executed
operation. INFO, matching settings and a new session do not establish that old
requests or responses are absent. An accepted unverified-history policy remains
subject to that uncertainty; avoid routine warnings, but keep the risk in help
and documentation and expose actual failures. A verified handover must still
check its stated evidence and reject contradictions.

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

Cancellation APIs and cancellable native HID calls are not required. Closing a
channel handle prevents new calls and waits for its admitted calls to complete
or fail; each caller receives its own outcome. Calls racing with close are
either admitted and tracked or rejected as closed. Other handles remain usable
subject to the channel gate. Expose an unbounded native call rather than
claiming a deadline can interrupt it or that close is bounded.

Close or interruption does not roll back submitted I/O. If the session remains
open, retain a pending request until it resolves or its deadline; do not release
the channel for a replacement while awaiting its response. If the session ends
without a committed response, report unknown completion. A committed response
remains known even if a later INFO check or external-select cleanup fails;
report that failure separately. Session close prevents new calls and invalidates
handles. After transport failure, continuation requires the caller's direction
under the applicable uncertainty.

## Logical host APIs

These language-neutral signatures describe proposed OpenHIDBus-native
capabilities, not existing method names or a wire change. Bindings may use
idiomatic names, resource management and errors; their handles share the
session and validated channel state. The [language API mapping](#proposed-language-api-mapping)
distinguishes compatibility surfaces from OpenHIDBus extensions.

### Session and adapter information

```text
discover()                                    -> AdapterCandidates
open(candidate, history | management_only)    -> HostSession
session.information()                         -> AdapterInformation
session.i2c(channel)                          -> I2cChannel
session.spi(channel, board_polarity_mask, selection_safety) -> SpiChannel
session.reset_usb(reset_safety)               -> ResetOutcome
session.request_system_reset(reset_safety)    -> ResetOutcome
session.close()

information.identity()                        -> DeviceIdentity
information.read_system_status()              -> SystemStatus
information.read_i2c_info(channel)             -> I2cInfo
information.read_spi_info(channel)             -> SpiInfo
```

`history` selects the handling of earlier session traffic; the user is
responsible for [exclusive access](#opening-and-ownership). A `management_only`
open permits information reads and an explicitly requested adapter-wide reset,
but no channel Output. It is not a guarantee that the session cannot change
device state: a reset affects the adapter. Information calls themselves do not
reset it. Before any protocol write, including a System Reset Feature write,
complete the protocol's [discovery](../reference/openhidbus-protocol.md#discovery),
including report-declaration checks. A read-only management open may not have
gathered that evidence; complete discovery before the write. Information calls
return validated snapshots, not proof that the stream is idle.
Order INFO reads and state commits per channel: an older or
ambiguously ordered observation cannot overwrite a newer confirmed state or
satisfy a post-command check. Submit each such check after the command response
without blocking the shared Input reader.

Validate channel numbers against Device Identity. SPI handles share a trusted
board-wide polarity mask and require separate
[physical-safety evidence](../reference/openhidbus-host.md#spi-configuration);
unverified safety does not permit exchanges, configuration changes or resets.

For an adapter-wide reset, `reset_safety` supplies board-specific assurance for
every affected SPI channel, including channels without open handles. A
declaration of no external selects covers only the declared channel; otherwise
the caller or backend supplies the corresponding owner and safety evidence.
The session performs the interface-wide barrier and assessment described in
[opening and ownership](#opening-and-ownership); the CLI passes the evidence
through the library rather than resetting the backend directly.

At startup, discover and validate the selected adapter with a `management_only`
open, collect and check the assurances, then issue the explicitly requested
reset. Report refusal, accepted request or uncertain outcome without repeating
it. Keep channel Output stopped through recovery. On session change or
disconnect invalidate old handles; after an uncertain reset, do not treat them
as safe to reuse. Rediscover and identify the intended adapter before admitting
channel Output. A new session alone neither excludes old host-buffered traffic
nor resolves an earlier operation's outcome.

The two reset kinds have different recovery boundaries:

- **USB reset:** An accepted request does not itself prove a usable new session.
  Follow the caller's history policy and the
  [recovery guidance](../reference/openhidbus-host.md#recovery); a reset alone
  does not establish verified history.
- **System Reset:** Before writing, stop channel Output and exclude earlier
  System Reset writes, including writes that could still arrive. The protocol
  permits this reset before excluding earlier channel traffic, but requires
  excluding old traffic before using the new session. An `unverified` history
  choice cannot waive that boundary. Follow the
  [ownership rules](../reference/openhidbus-protocol.md#usb-sessions).

  A completed reset write confirms acceptance, not completion. A later valid
  `Ready` from the same adapter confirms restart after an accepted write or an
  observation of `Rebooting`. A changed session ID alone does not. If
  acceptance is uncertain, `Ready` alone does not prove that the write was
  accepted or completed. Keep Output stopped until completion is confirmed, or
  reliable evidence establishes that the write was not accepted and cannot
  still arrive. Otherwise stop and report the uncertainty; a separate
  caller-authorized recovery must follow the
  [reboot guidance](../reference/openhidbus-host.md#recovery). Do not
  automatically repeat the write or assume a USB reset cancels an accepted
  reboot. See the [System Reset contract](../reference/openhidbus-protocol.md#system-reset-report-0x02).

### I2C channel

```text
i2c.read_info()                               -> I2cInfo
i2c.set_clock(rate_hz)                        -> ControlResult
i2c.transfer(address, write_data, read_length, rate_hz?) -> BusResult
i2c.read_counted(address, write_data, rate_hz?) -> BusResult
i2c.probe_write(address, rate_hz?)            -> BusResult
i2c.probe_read(address, rate_hz?)             -> BusResult
i2c.reset()                                   -> ControlResult
i2c.close()
```

`transfer` performs one write, read or combined transaction; empty transfers
are rejected, not converted into probes. Count-prefixed reads and explicit
probes require the corresponding capabilities. Validate addresses and limits
as specified by the [protocol](../reference/openhidbus-protocol.md#i²c-transfer).

Document for native API callers that a read-direction probe can leave a target
holding the entire bus even when INFO reports ready. An ACK does not identify a
device, and `BUS_ERROR` or `BUS_TIMEOUT` does not mean no device is present.
If later operations persistently report `BUS_BUSY`, stop probing and use a
board-specific recovery procedure; an adapter or USB reset is not guaranteed to
free the bus. See [I²C sentinel transfers](../reference/openhidbus-host.md#i2c-sentinel-transfers).

Capture an exact I²C rate with each operation and hold the channel gate through
clock preparation, INFO and bus work. Reject rates outside 1 Hz to 1 MHz
locally; the caller must select a rate safe for the bus. An omitted rate uses
the current validated clock captured under the gate; on an eligible ready
channel, do not send a clock command solely to establish local history. Set a
requested different rate, or set the intended rate in state 3 even when it
matches the reported clock. Check INFO after the command before bus work. Do
not send a clock command to an inhibited or resetting channel merely to
establish history. Track clock state and invalidate it after a session change
or uncertain outcome. A standalone `set_clock` does not reserve the rate for
handles with an explicit rate. If preparation fails, preserve its result and
send no bus operation.
Unverified observations do not prove the channel is idle or old traffic absent;
apply the [host reference](../reference/openhidbus-host.md#preparing-a-channel)
to handover and reset decisions.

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
    configuration?: SpiConfiguration, clock_ceiling_hz?,
    chip_select, mode, bit_order, select_active_high, duplex,
    write_data, read_length, fill
```

Capture the complete configuration and clock ceiling with each exchange. If
configuration is omitted, use the validated current settings under the channel
gate without changing them. If a ceiling is omitted, use the reported current
clock. An unsupported or unsafe current configuration must be rejected.
Validate the request and trusted board-wide polarity mask before preparation;
reject a conflicting direct `set_config` as well. Hold the channel gate
through setting changes, their INFO checks and the exchange. A standalone
configuration call does not reserve settings for a later exchange. One call
is one exchange and, with automatic select, one select interval; full-duplex
write and read lengths need not match.

When no ceiling is requested, a ready channel uses its current clock under the
chosen history policy without a clock command solely to establish local
history. For an explicit ceiling, reuse a confirmed clock for the same ceiling
in the same session; otherwise set the ceiling and check INFO again. Invalidate
the association after a session change, uncertain outcome, failed check or
loss of the evidence required by the chosen policy. With unverified history,
an accepted confirmation can be stale and is not proof of synchronization.
If preparation fails, send no exchange and preserve the control result and
INFO-check failure.

With automatic select disabled, an exchange also requires an external-select
coordinator supplied by the caller or backend. The logical coordinator contract
is:

```text
coordinator.prepare_exchange(request) -> selection and first-edge assurance
coordinator.finish_exchange(request, outcome) -> success or error
coordinator.notify(event)             -> success or error
outcome = not_executed(error) |
          peer_result(BusResult, attribution) |
          completion_unknown(error)
attribution = established | unverified
```

`prepare_exchange` provides the selection and first-edge assurances in the
[host reference](../reference/openhidbus-host.md#spi-configuration). Hold the
channel gate through `finish_exchange`, including cleanup after potentially
effective preparation or an uncertain result. Preserve the original outcome
and any cleanup failure; block reuse when safety cannot be confirmed.

Before calling `prepare_exchange`, the session must establish that neither
earlier SPI work nor old host-buffered Output can still produce clocks on that
channel, including after an unanswered automatic-select exchange. A new session
plus exclusion of old host-buffered traffic, or equivalent evidence, can
establish that boundary. An inactive select, INFO, caller consent or a new
session alone cannot. Carry physical uncertainty across close, disconnect,
handover and session change; reopening does not disarm hardware. Before a new
owner exchanges, changes SPI configuration or resets the channel, require
board-specific evidence that external selects are inactive and disarmed with
no pending rearm. If the evidence is unavailable, block those operations.

`not_executed` describes the exchange, not physical effects of preparation;
use it only when execution is excluded by delivery and ordering evidence,
including any stale Output. For an outstanding request that fails or loses
its session, still report completion unknown to its caller as required by the
host reference; delivery evidence is separate.
Pass `established` only when available evidence attributes the committed
response to this exchange; otherwise pass `unverified`. A peer result with
unverified attribution, including `OK` or a no-execution status, may be stale
and does not establish that the current exchange has stopped. A valid
`INTERNAL` response also does not establish that clocks stopped. In either
case the coordinator needs independent board-specific evidence or the
uncertain-completion safety procedure before cleanup. Preserve the peer result
under the selected history policy and report physical or cleanup uncertainty
separately; do not silently retry or force deselection.

The coordinator is shared by channel handles and notified of aborts, resets
and session changes, including before a requested reset. Serialize replacement
with channel operations; replace it only after the owner confirms the select is
inactive and disarmed with no pending rearm. Callbacks must not block the Input
reader or wait for operations on their owning session; reject direct
same-session re-entry and expose unbounded waits. A binding unable to provide
the required coordination must reject external-select exchanges.

### Channel reset and restrictions

A channel reset is caller-directed and requires a board-specific safety
assessment. Reset cannot synchronize a stream or resolve earlier work; an
inhibited channel requires a synchronized stream before reset. For SPI, retain
a verified pre-reset INFO snapshot and the clock history needed to determine
the expected state. After `OK`, check fresh INFO against the expected session,
state, clock and every pre-reset SPI setting before another request. A failed
INFO read preserves the `OK` and leaves the check pending; follow the
[host reference](../reference/openhidbus-host.md#preparing-a-channel) for
bounded rereads and an inhibited channel.

If valid same-session INFO shows an SPI setting mismatch after a successful
reset, the session's channel state records a restriction for the rest of that
session. Leave the channel unused; neither later matching INFO nor
`SET_CONFIG` clears it. Preserve the snapshot, pending check and any known
session-long restriction across a trusted handover. A new session clears the
old session's restriction but does not itself exclude old host-buffered traffic
or establish physical safety.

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

## Host command-line tools

The [Python CLI](../../host/python/README.md) implements a bounded set of I²C
and SPI commands and read-only `device list` and `device info` on Linux. The
[.NET CLI](../../host/dotnet/README.md) provides read-only discovery and Linux
device information. Other frontends and the shared profile below are proposed.

Current Python does not verify earlier session history or coordinate other
processes. Its USB reset entry point is unavailable until adapter-wide SPI
safety can be assessed. SPI requires a board-wide polarity mask and an
explicit no-external-selects declaration; verify both before use. Python is
the reference frontend; future frontends must match shared syntax, output,
exit behavior and safety rules, though platform-specific diagnostics may vary.

### Shared command syntax

The proposed Python, .NET and Rust front ends use the same `ohbp` command
names and supported syntax below. All three implement subsets; the Rust
frontend currently supports only read-only device listing and information.
Full conformance to this shared profile remains proposed.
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
ohbp device info [--device PATH]
ohbp device list

ohbp i2cget [--reset-usb-on-start] [I2C-OPTIONS]
            I2CBUS CHIP [DATA [MODE [LENGTH]]]
ohbp i2cset [--reset-usb-on-start] [I2C-OPTIONS]
            I2CBUS CHIP DATA [VALUE ...] [MODE]
ohbp i2ctransfer [--reset-usb-on-start] [I2C-OPTIONS]
                 I2CBUS DESC [DATA ...] [DESC]
ohbp i2cdetect [--reset-usb-on-start] [I2C-OPTIONS] [--probe-mode write|read]
               [--start-address ADDRESS] [--end-address ADDRESS] I2CBUS

ohbp spidev_test [--reset-usb-on-start] [SPI-OPTIONS] --channel CHANNEL --cs SELECT
                  [-s HZ] -p PAYLOAD
```

`I2C-OPTIONS` stands for `COMMON-OPTIONS [-y] [--i2c-rate-hz HZ]`.
`SPI-OPTIONS` stands for `COMMON-OPTIONS [-D PATH]`
`[--spi-cs-polarity-mask MASK] [--mode MODE | [-H] [-O]]`
`[-L] [-C] [-b BITS] [-d US] [-w US] [-v]`. `COMMON-OPTIONS` is:

```text
[--device PATH] [--config FILE] [--confirm-board]
[--history unverified]
[--no-external-selects CHANNEL]...
```

Python implements these configuration and history options. Put options before
positional operands, after the subcommand; `-h` displays help without bus
access. See the [Python README](../../host/python/README.md) for current flags.

| Syntax | Shared profile |
| --- | --- |
| I²C selector and confirmation | `I2CBUS` is an OHBP I²C channel number, not a Linux bus number or name. I²C commands request confirmation unless `-y` is supplied. |
| `i2cget` | With no `DATA`, read one byte. With `DATA`, modes `b`, `w` and `i` read a byte, word or fixed-length I²C block; `b` is the default. `LENGTH` applies only to `i`, defaults to 32 and is limited to 1–32 bytes. |
| `i2cset` | `DATA` without values writes one byte (`c`). With values, `b` is the default; `b` and `w` take one value, and `i` takes 1–32 bytes. Words use SMBus little-endian order. |
| `i2ctransfer` | A descriptor is `rLENGTH[@CHIP]` or `wLENGTH[@CHIP]`, with a positive decimal length. The first descriptor supplies `CHIP`; a following descriptor may reuse it. Supply exactly `LENGTH` explicit bytes after a write descriptor. Support one read, one write, or one write followed by one read to the same address; the pair is one combined transaction. |
| `i2cdetect` | Scan `0x08`–`0x77` by default, using write-direction probes. The OpenHIDBus range and probe-mode options select a narrower range or read-direction probes; they do not enable reserved addresses or substitute a different probe. |
| `spidev_test` | `--channel`, `--cs` and payload are required. Speed is an optional ceiling in Hz. `-p` accepts literal text and `\xHH` byte escapes. Mode defaults to 0; `-H` sets CPHA and `-O` sets CPOL. `--mode` cannot be combined with either. `-L` requests least-significant-bit first; `-C` expects an active-high select and must agree with the board mask. Only 8-bit words and zero explicitly requested delays are supported; existing channel delays remain in effect. |

`CHIP` and scan bounds are seven-bit addresses in `0x08`–`0x77`.
`DATA` is an 8-bit register or short-write byte; numeric operands accept
decimal or `0x`-prefixed hexadecimal. Transfer lengths and SPI payloads must
also fit advertised channel limits. Unsupported modes, flags and message
sequences fail before bus activity rather than being approximated, split or
retried. In particular, Linux `-f`, `-a`, PEC, arbitrary I²C message lists,
SPI file I/O, automatic test patterns and nonzero SPI delays are outside this
profile. The upstream `i2cdetect` positional range and `-q` / `-r` switches
are not aliases for the OpenHIDBus scan options.

In the target, `--device PATH` selects the readable HID backend path shown by
`device list`; `-D PATH` is its SPI alias. A backend path is not necessarily a
Linux device node. Listing is read-only candidate discovery, not validation of
adapter identity. Display each path as a JSON string: escape quotes and
backslashes as required by JSON, and use JSON escapes for nonprinting or
terminal-control characters. Printable Unicode may be shown directly when the
output encoding supports it, or escaped otherwise. The quotes and escapes are
presentation, not part of the path.
`--device` takes the literal path, not its JSON representation. Quote it as
required by the user's shell; for example, the listed path `"adapter 1"` is
passed as `--device 'adapter 1'` in a POSIX shell. For paths containing control
characters, decode the JSON string and pass the resulting literal argument
using the shell's facilities or a subprocess API. For example, the displayed
JSON string `"bus\u001bport"` can be passed by Python without shell parsing:

```python
import subprocess

subprocess.run(["ohbp", "device", "info", "--device", "bus\u001bport"], check=True)
```

Support a path only when the frontend can represent it and pass it to the
backend without loss. If a candidate path cannot be represented, report the
limitation without printing unsafe bytes; `device list` exits with an error.
Such a candidate still counts when deciding whether selection is ambiguous.
Do not silently select a different candidate or open an unrepresentable path.
With exactly one candidate, a command may omit the path. With multiple
candidates, every command that opens an adapter must specify the path on that
invocation; a configuration file must not choose one implicitly. With no
candidates, a missing path when several exist, or an invalid or ambiguous
provided path, fail before opening an interface.
Revalidate the selected candidate before use. `device list` needs no path.
Paths may change or be reused and are not proof of adapter or board identity.

The Python CLI uses literal paths and JSON-safe presentation. A path is not
proof of identity; verify the intended adapter and board before bus access.

`--channel` and `--cs` select the SPI channel and select line. Scan direction
and bounds are explicit; read-direction probes can leave the bus stuck. The
optional `--reset-usb-on-start` on I²C and SPI commands requests an
adapter-wide USB reset in the target; current Python rejects it. Device
discovery remains read-only and does not accept this option.

After a requested reset, repeat discovery and establish that the returned
adapter is the intended one before any channel Output or applying saved
board settings. A matching path, session ID, protocol identity or a sole
candidate alone does not establish board continuity. Earlier `--confirm-board`
confirmation may carry across the reset only if board-specific evidence or
the operator's observation establishes that the same board remains connected;
otherwise obtain fresh explicit confirmation of the returned board and
settings, or stop if confirmation is unavailable. `-y` does not supply it.
Reassess safety after reset before affected SPI work. If the returned candidate
is ambiguous, stop rather than guess; rediscover and select explicitly without
automatically repeating the reset. This does not change the normal
one-candidate default before reset.

#### CLI configuration

The target accepts options, an explicitly named JSON file, or both; it does not
search for a default file. It requires `version: 1` and uses `device`,
`history`, `i2c[CHANNEL].rate_hz`,
`spi[CHANNEL].polarity_mask` and `spi[CHANNEL].external_selects`. Channel
keys are canonical decimal `0`–`15`. Saved I²C rates, SPI masks and
external-select declarations are board-specific settings and require a device
path. Rates and masks are integers; the only external-select declaration is
the string `"none"`. For example:

```json
{
  "version": 1,
  "device": "backend-path-1",
  "history": "unverified",
  "i2c": {"0": {"rate_hz": 100000}},
  "spi": {"0": {"polarity_mask": 0, "external_selects": "none"}}
}
```

This example assumes channel 0 exists in both families, its I²C devices
tolerate 100 kHz, and the SPI channel has only active-low selects and no
external selects. It is not evidence that any connected board meets those
conditions. JSON string escaping applies to `device`; its decoded value is the
literal backend path. For example, when the file is named `board.json`,
`ohbp i2cdetect --config board.json --confirm-board -y 0` uses the saved
settings only after the user checks the connected board. With multiple
candidates, that command also needs `--device PATH`.

CLI rate and history override file values; device paths and
SPI masks must agree. If the file supplies a path, it must match the selected
candidate but does not identify the connected board: it may have been reused.
Before applying saved board-specific settings, including before an
adapter-wide reset that depends on them, require `--confirm-board` on that
invocation. It explicitly declares that the user has checked that the
connected board and saved settings match. Neither a matching path nor `-y`
counts as confirmation; never persist or infer it. Confirmation is not
authentication or a substitute for assessing current external-select and reset
safety.

Reject invalid or duplicate keys, repeated scalar
options, unadvertised channels, and missing, conflicting or already-unverifiable
requirements before Output or reset. Bus work defaults to unverified history.
An omitted I²C rate or SPI ceiling uses the current validated INFO clock,
which may differ from the startup rate; prepare it before bus work. The user
must verify that the rate is safe for the attached devices.
SPI also needs the board-wide mask and physical-safety assurance. The user
must ensure exclusive access. Unverified history carries the risk of stale
traffic and uncertain earlier work; it does not establish synchronization.
CLI help and documentation must explain that earlier traffic can be mistaken
for the current operation and that even a successful-looking result may be
stale. Bus commands do not print a per-command history warning.

A reset requires explicit intent and safety assurance for every SPI channel,
including unopened channels. A `none` declaration covers only its channel;
otherwise a trusted owner or backend must provide assurance. A safe explicit
reset may establish a new session, but cannot by itself exclude old
host-buffered traffic. There is no implicit reset or retry.

Verified CLI history is deferred: no evidence source or backend check is
specified for the proposed CLI. Reject `verified` in a file or option before
Output or reset until a documented and tested provider can establish the
boundary described in [verifying history](../reference/openhidbus-host.md#sharing-and-handover),
including exclusion of earlier requests and mistakable Input. A flag, file
value, exclusive access, matching session ID or USB reset alone is not that
evidence.

#### SPI payload bytes

The target interprets `-p` as Unicode text: encode literal characters as
UTF-8 without normalization, and replace each `\xHH` with the single byte
given by its two hexadecimal digits. Other backslashes are literal; an
incomplete or non-hexadecimal `\x` escape, an unencodable argument, or an
empty payload is a parser error before bus access. Escapes may represent any
byte, including `\x00` and bytes that are not valid UTF-8. For example, the
literal `A` followed by U+00E9 and `\xff` produces `41 c3 a9 ff`. Quote
payloads to prevent shell interpretation.

The Python CLI applies this UTF-8 rule; its tests cover literal Unicode,
arbitrary byte escapes and unencodable arguments.

#### Shared output and exit behavior

Frontends use the same output and exit behavior. Print requested read data to
stdout and diagnostics to stderr. If a validated error response contains
reliable data for an explicitly requested read, print only those bytes to
stdout as lowercase `0xNN` values separated by single spaces and followed by a
newline, for I²C and SPI alike. For example, one byte of an incomplete word
read is `0x12`, not a padded word. This also applies if all requested read
bytes arrived but the operation later failed. Identify the data as belonging
to a failed operation on stderr, explicitly saying when it is partial, and
return a failure exit code. If no read bytes are reliable, print no read data.
Report the peer status and reliable read and write counts on stderr; display
unknown write progress as `unknown`, not as a byte count. Do not invent data
for unknown completion or print unsolicited payloads.

Scan results distinguish accepted ACK, accepted NACK (`--`) and addresses
without an accepted result (`??`). An accepted response follows the selected
history policy; with unverified history even an ACK or NACK may be stale. On
an error or interruption, retain accepted results, mark addresses without an
accepted ACK or NACK `??`, including unattempted addresses, and report an
incomplete scan on stderr. An interrupted probe may have executed; do not
retry it automatically. These output guarantees apply while the output streams
remain writable. `device list` reports candidate paths; `device info` reports
adapter and channel information. Neither probes peripherals. Python prints
reliable partial read data and preserves accepted scan cells on interruption.
Its session-level interruption handling is not yet complete.

The target exits 0 on success, 2 on parser errors, 130 on interruption and 1
on other failures.
Diagnostics distinguish peer errors, transport failures and unknown completion,
preserving known status and progress. Do not log addresses or payloads by
default; explicit read results and verbose SPI output are caller-requested.
See the [Python README](../../host/python/README.md) for current output.

For successful operations, these stdout examples are shared-profile targets;
each shown line ends in a newline. Warnings and clock diagnostics are separate
on stderr.

| Operation | Example stdout |
| --- | --- |
| I²C byte read | `0x12` |
| I²C word read of bytes `34 12` | `0x1234` |
| I²C block or `i2ctransfer` read of bytes `12 34` | `0x12 0x34` |
| I²C write without a read | empty |
| Non-verbose SPI exchange receiving bytes `12 34` | `1234` |

Verbose SPI prints `TX |` and `RX |` lines with uppercase, space-separated
bytes. A scan prints columns `0`–`f` and rows `00:`–`70:` with one cell per
address: lowercase two-digit address for accepted ACK, `--` for accepted NACK,
`??` for no accepted result and blanks outside the requested range. For
example, the populated part of a row may read `08 -- 0a ??`. Flush accepted
cells as they become available.

`device list` prints candidate paths as the JSON strings described above;
ordering is not identity. `device info` prints the selected path, protocol and
session, channel counts, and each channel's information or an explicit
unavailable indication. These examples and output shapes are test targets, not
evidence that all frontends implement them.

### Examples and discovery

In the target, a user with multiple candidates selects a path for each
adapter-opening command. Replace `backend-path-1` with a path from the list:

```sh
ohbp device list
ohbp device info --device 'backend-path-1'
ohbp i2cdetect --device 'backend-path-1' --history unverified \
  --i2c-rate-hz 100000 -y --start-address 0x50 --end-address 0x57 0
```

These examples assume one candidate:

```sh
ohbp i2cdetect --history unverified --i2c-rate-hz 100000 \
  -y --start-address 0x50 --end-address 0x57 0
ohbp spidev_test --history unverified --channel 0 --cs 0 \
  --spi-cs-polarity-mask 0x00 --no-external-selects 0 \
  --mode 0 -s 1000000 -p '\x9f\x00'
```

The SPI example assumes a board verified to have only active-low selects and
no external selects on channel 0.
Scan only buses whose peripherals tolerate the chosen probe. Only ADDRESS_NACK
means no response; other errors stop the scan.

## Language bindings and evidence

| Language | Intended surface | Current scope |
| --- | --- | --- |
| Python | Python-native channels, optional SMBus-style and spidev-style facades, and the CLI | The [Python project](../../host/python/README.md) contains a pre-alpha library, direct HID support and fake-backed tests. It is not a drop-in replacement. |
| .NET | Idiomatic disposable APIs and optional `System.Device` mappings | The [.NET project](../../host/dotnet/README.md) has a historical codec, current-protocol codecs, a read-only HidSharp/Linux path and experimental bus APIs requiring a caller-supplied backend and explicitly unverified history. No bundled channel-I/O backend is available. |
| Rust | A Rust-native host API and optional compatible trait adapters | The [Rust project](../../host/rust/README.md) has unpublished current-protocol codecs, Linux HIDAPI discovery/Feature access, a read-only CLI subset and experimental tracked I²C and automatic-select SPI APIs. Its explicit-path Linux usbfs backend uses `nusb` rather than HIDAPI writes and has not been hardware-validated. Channel reset requires caller-evidenced fresh or in-process handed-over history; an explicitly authorized System Reset write is also available. External-select coordination, cross-process handover and automatic recovery are not implemented. |

Use the same protocol scenarios and independently reviewed current vectors for each
implementation, with fake backends for framing, concurrency, error, close and
interruption paths. Separately test each OS/backend combination and hardware
fixture. The [conformance plan](../reference/openhidbus-conformance.md) is
not itself execution evidence; the existing
[historical corpus](../../tests/conformance/README.md) does not establish current
conformance. Record what was actually tested and do not infer cross-language,
OS or hardware compatibility from another implementation's results.

### Backend capability and evidence

These are current documentation and investigation targets, not conformance pass
claims. Record the exact OS, backend and version with each result; an unknown
entry is not an unsupported-feature verdict.

| Candidate | Report layout and discovery | Ownership and native waits | Suspend, queue loss and reconnect |
| --- | --- | --- | --- |
| Python HIDAPI on Linux | Candidate discovery, INFO decoding, conservative report-declaration checks and sysfs interface/endpoint checks have fake-backed tests | External ownership coordination is required; synchronous native calls may be unbounded | Not established for the current direct path |
| Python HIDAPI on Windows or macOS | Bus access requires a supported clock and validated report declarations; USB interface and endpoint properties are not checked | Exclusivity and wait behavior are unverified | Unverified |
| .NET HidSharp / Linux hidraw | Read-only candidate listing, report declaration checks and counted Linux x64/arm64 Feature reads implemented; USB interface and endpoint checks remain incomplete | Ownership and native waits are unverified | Unverified |
| Rust HIDAPI / Linux | Read-only discovery, report declaration checks and counted Feature reads implemented; endpoint checks remain incomplete | Unverified | Unverified |
| Rust nusb / Linux usbfs | Explicit USB path, report and active interface checks implemented | Claims the interface without detaching its kernel driver; hardware behavior unverified | Queue and ordering logic has fake-backed tests; suspend and reconnect on hardware unverified |

For each claimed combination, record tests for report ID and length
normalization, interrupt versus Feature I/O, descriptor or OS-parsed
capabilities, exclusivity, native-call deadlines, suspend timing, queue
capacity and loss reporting, and disconnect/reconnect with buffered traffic.
Record any OS-issued or deliberately probed `GET_REPORT(Input)`, its result
and whether interrupt traffic continues, as described in the
[conformance plan](../reference/openhidbus-conformance.md#what-a-result-shows).
Include the fixture, versions, outcomes and omissions; do not promote a fake
or one OS result to hardware or cross-platform evidence. See the
[Python backend status](../../host/python/README.md#hidapi-backend-status)
and [conformance evidence levels](../../tests/conformance/README.md#evidence-levels).

For the target architecture, missing mandatory report-layout evidence prevents
protocol writes, including channel Output and System Reset Feature writes;
OS-parsed capabilities may establish it where the raw descriptor is unavailable.
The user must ensure exclusive access regardless of whether the backend enforces
it. Follow the [deadline and queue guidance](../reference/openhidbus-host.md#sending-requests)
when suspend timing, native waits or capacity are unavailable; do not promise
losslessness or an interruptible deadline without evidence.

## Proposed language API mapping

The following API profiles are proposals, not claims of implemented drop-in
compatibility. They have not been fully reviewed against the current protocol.
The protocol and host references govern any conflict, including recovery and
wire behavior. MUST in these profiles describes the proposed library contract,
not an additional wire requirement.

Each profile distinguishes the **upstream-compatible subset**, proposed
**OpenHIDBus extensions** and **limits or differences**. Compatibility is a
test target, not a claim that every upstream API or behavior is supported.
Session, history, board-safety and detailed result handling are
OpenHIDBus-specific facilities, not additions to the upstream libraries.

### Python compatibility goal

The proposed compatibility distribution provides `smbus2` and `spidev` import
names so supported applications can run without source changes. The test
targets are `smbus2` 0.6.1 and `spidev` 3.8, not evidence of compatibility.
Unsupported calls fail explicitly without bus activity.

Constructor arguments are logical selectors resolved by a configured route,
not necessarily Linux device nodes. Routes supply the adapter and channel,
I²C rate or SPI board polarity and physical-safety evidence, plus history
policy. The user ensures exclusive access. Ambiguous or incomplete routes fail
before Output.
Package coexistence and the route format remain to be designed.

### I²C API

All bindings follow the shared [I²C channel](#i2c-channel) clock and
serialization rules.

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

**Optional upstream adapter:** A proposed
[`embedded-hal` 1.0 I²C adapter](https://docs.rs/embedded-hal/1.0.0/embedded_hal/i2c/trait.I2c.html)
preserves the trait's transaction boundaries for a bounded subset. Adjacent
operations of the same kind may be combined into a read, write or
capability-gated write-read; read-then-write, other unsupported sequences and
empty buffers fail without bus access.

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

**Limits and differences:** The target rejects `xfer`, explicitly requested
nonzero delays and oversized transfers instead of splitting them. The current
Python facade preserves existing channel settings, including delays, and
rejects an unsafe polarity or unsupported selection rather than reconfiguring
them.

#### C# / .NET: `System.Device.Spi`

**Upstream-compatible subset:** The proposed binding returns a
[`System.Device.Spi.SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice).
Each read, write or full-duplex transfer uses one select interval.

**OpenHIDBus extensions:** `OpenHidBusSpi.Open(settings, boardPolarityMask,
selectionSafety)` is a proposed factory, not a `System.Device` method. The
caller or backend supplies the trusted board-wide mask and board-specific
physical-safety evidence; neither is inferred from one select or from INFO.
Missing or invalid assurance prevents configuration changes and exchanges.

**Limits and differences:** Unsupported widths, unequal full-duplex buffers
and over-limit transfers fail. This profile requires automatic select,
four-wire mode and zero configured delays. Check the current validated settings
under the channel gate before each exchange, treating INFO's `0xff` word delay
as unsupported rather than a configured delay. If the settings do not meet the
profile, reject the operation rather than silently changing them. A caller may
explicitly request a safe configuration through the native API before using the
profile.

#### Rust: OpenHIDBus-native API

**OpenHIDBus-native API:** The proposed API uses typed SPI settings, a trusted
channel-wide polarity mask and explicit read/write buffers. `transfer`,
`transfer_in_place`, `read` and `write` each preserve one select interval;
full-duplex buffers must match. These names resemble
[`embedded-hal` SPI methods](https://docs.rs/embedded-hal/1.0.0/embedded_hal/spi/trait.SpiDevice.html)
but do not make the native API an `embedded-hal` implementation.

**Optional upstream adapter:** A proposed
[`SpiDevice` adapter](https://docs.rs/embedded-hal/1.0.0/embedded_hal/spi/trait.SpiDevice.html)
is deferred until its failure-time behavior can be reconciled with and
validated against the trait contract; the native SPI API remains the target.

**Limits and differences:** A future SPI adapter's candidate subset is exactly
one nonempty `Read`, `Write`,
`Transfer` or `TransferInPlace` operation; `Transfer` requires equal buffer
lengths. `DelayNs`, multiple operations, empty operations and empty
transactions would be rejected before Output or select assertion, rather than
split or approximated. This is narrower than the trait's general transaction
and unequal-length transfer semantics.

A timeout or `INTERNAL` result can leave an SPI exchange physically active
after the host reports an error. Do not claim that select is inactive or that
the transaction has finished. Preserve the original outcome and any cleanup
failure, block affected exchanges and configuration changes until safety is
established, and follow the [external-select safety procedure](../reference/openhidbus-host.md#spi-configuration).
Do not force deselection or retry automatically. Before implementing or
claiming a `SpiDevice` adapter, verify whether its required transaction and cleanup
semantics can be met under those failure conditions without violating that
procedure. No such compatibility has been established.

### Upstream API references

* [`smbus2` API reference](https://smbus2.readthedocs.io/en/latest/api.html) (latest documentation)
* [py-spidev 3.8 API documentation](https://github.com/doceme/py-spidev/blob/v3.8/README.md)
* [`.NET I2cDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.i2c.i2cdevice)
* [`.NET SpiDevice`](https://learn.microsoft.com/en-us/dotnet/api/system.device.spi.spidevice)
* [`embedded-hal` 1.0 API](https://docs.rs/embedded-hal/1.0.0/embedded_hal/) (optional adapter target, not the native API)

## Design verification scenarios

The following are proposed host-level checks, not a record of executed tests:

| Area | Proposed checks |
| --- | --- |
| Session and ownership | Exercise ambiguous selection, handles sharing one session, INFO ordering, close and session change. Check that history policy and its risks are documented without routine history-difference warnings or assuming exclusive access proves synchronization. |
| Channel settings | Interleave handles with different I²C rates and SPI settings. Check clock initialization, shared polarity, ceiling reuse and failure before dependent bus work. |
| External selection | Test direct and hardware-coordinated selection, callback re-entry, process loss, cleanup failure and later loss of safety assurance. Include a stale matching response accepted under unverified history while the current exchange is still clocking, plus uncertain completion and `INTERNAL`. |
| Request lifecycle | Race Input, END handoff, write completion, timeout and close. Include stale END, late control responses, independent-channel failures and shared queue loss; preserve outcomes and delivery evidence separately. |
| Recovery | Test explicit resets, including `RESOURCE_BUSY`, and both adapter-wide reset kinds with unopened SPI channels, unavailable owners and unsafe cleanup. Include changed, reused and ambiguous paths on return, fresh board confirmation and unattended failure without another reset. Verify `management_only` information reads do not reset or send channel Output; a reset needs explicit intent and safety assurance. A System Reset write also requires completed discovery, including report-declaration checks. |
| API mapping and results | Test routes, capability failures, transaction boundaries, partial progress and failed INFO checks. Compare supported compatibility APIs against their pinned upstream versions, including SPI failure-time select behavior. |
| CLI contract | Test zero, one and multiple candidates; literal paths, old-selector collisions, JSON escaping and unrepresentable paths; path reuse and saved-board confirmation before Output or reset. Test history selection and guidance, deferred verified mode, explicit reset, UTF-8 payloads, the successful output examples, partial word and SPI reads, unknown counts, interrupted scans and exit classes across frontends. |

Also verify these boundaries:

| Situation | Expected host behavior |
| --- | --- |
| SPI reset succeeds but INFO settings mismatch; later INFO matches or the owner hands over | Keep the channel unused for the session; do not send corrective `SET_CONFIG`. Preserve the known restriction across handover. |
| A provisional control `OK` remains unattributed at timeout | Report unknown completion and attempt the transport-failure INFO read, but block later requests. If attributed, perform the post-command check after attribution; if excluded, discard the candidate. If unresolved, caller consent does not unblock it. |
| An unanswered automatic-select exchange or old Output can still clock before external selection | Do not call `prepare_exchange` until earlier work and old Output are excluded. Test close, handover and new session with and without evidence; also require inactive, disarmed external selects with no pending rearm. |
| .NET SPI profile lacks safety evidence or current settings do not meet its profile | Reject before configuration changes or exchange, including when another handle changed the settings. Accept INFO's unsupported word-delay sentinel as no configured word delay. An explicit safe native configuration may precede a later attempt. |
| A read-direction probe is followed by persistent `BUS_BUSY` | Preserve the failure, do not probe again automatically, and give board-specific recovery guidance without promising that adapter or USB reset frees the bus. |

These are proposed checks, not evidence that the API or CLI profile is
implemented.

For System Reset, also exercise these proposed host-level scenarios:

| Situation | Expected host behavior |
| --- | --- |
| Earlier System Reset write may still arrive | Do not submit a new System Reset write. |
| Reset is accepted with earlier channel traffic not yet excluded; the caller selects `unverified` | Keep new-session Output blocked until old traffic is excluded, even after restart and re-identification. |
| Reset write completes, then `session_id` changes before detach | Keep Output blocked; the changed ID does not confirm reboot completion. A subsequent valid `Ready` from the same adapter confirms restart; still apply the old-traffic boundary. |
| Reset write times out, followed by `Ready`, with acceptance and delivery unresolved | Report the reset outcome as uncertain; do not resume Output or repeat the write. A subsequent `Rebooting` observation followed by valid `Ready` from the same adapter can confirm restart; still apply the old-traffic boundary. |
| Reset write fails and reliable delivery evidence shows it was not accepted and cannot still arrive | Report the failure; do not claim a reboot occurred. Any continuation or separate recovery remains caller-directed and subject to the applicable safety and history rules. |

Use the [transport](../reference/openhidbus-conformance.md#transport),
[request lifecycle](../reference/openhidbus-conformance.md#request-lifecycle),
[SPI](../reference/openhidbus-conformance.md#spi), and
[ownership](../reference/openhidbus-conformance.md#usb-sessions-and-ownership)
scenarios alongside these host API checks. Record actual backend and hardware
evidence separately.
