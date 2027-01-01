# OpenHIDBus for .NET

The .NET host connects applications to [OpenHIDBus](../../README.md) I²C and
SPI adapters. It includes a core library and a command-line tool. The CLI
provides device discovery and information, operator-confirmed adapter reset,
an experimental I²C address scan, and bounded I²C and SPI command frontends.
Experimental native I²C and SPI APIs and bounded `System.Device.I2c` and
`System.Device.Spi` adapters are available in the library. The bundled channel
backend currently rejects all channel Output because it cannot prove ordering
between Input observation and actual Output initiation. Therefore the bus
frontends and library transfers do not currently execute bus operations.

The standard .NET discovery and CLI use HidSharp; there is no backend to
select. `--device` selects an adapter path, not a backend.

Current protocol codecs use the `OpenHidBus.Protocol` namespace.

See the [implementation status](implementation-status.md) for what is
implemented, missing and unverified.

## Requirements

- .NET 10 SDK to build from source, or the .NET 10 runtime to run the
  framework-dependent published CLI.
- The bundled channel backend, reset and bus commands require Linux x64 or
  arm64 and access to the adapter's `/dev/hidraw*` node. No udev rule is
  supplied; grant narrow access rather than making all HID nodes world-writable.
  A Feature-only macOS reader is implemented for `device info` and library
  discovery, but has not yet been validated on macOS or with hardware.
- An adapter using the current
  [protocol](../../docs/reference/openhidbus-protocol.md). The bundled backend
  uses HidSharp; its platform and verification limits are described in the
  [status snapshot](implementation-status.md).

## Quick start

From `host/dotnet` in a checkout, build and run the CLI:

```sh
dotnet build OpenHidBus.slnx
dotnet run --project OpenHidBus.Cli -- device list
dotnet run --project OpenHidBus.Cli -- device info
```

These commands discover candidates or read adapter information; they do not
send bus operations or reset the adapter. Use `--help` to display the
available commands without opening a device.
Use `--version` to show the CLI build's informational version without opening
a device. For the I²C and SPI commands, `-h` or `--help` can also follow
other options; an option value is not treated as a help flag.

To publish a framework-dependent Linux x64 executable and inspect a known
adapter:

```sh
dotnet publish OpenHidBus.Cli/OpenHidBus.Cli.csproj -c Release -r linux-x64 --self-contained false
./OpenHidBus.Cli/bin/Release/net10.0/linux-x64/publish/OpenHidBus.Cli device info --device /dev/hidraw5
```

Replace `/dev/hidraw5` with your adapter's actual path. Paths can change
after a replug or reset and do not authenticate the device. `device list`
prints HidSharp paths as JSON strings; pass the literal path without JSON
quotes or escape sequences. On Linux, its corresponding `/dev/hidrawN` path
is also accepted. Use `--device PATH` with either command to inspect only
that path; a filtered list does not claim to list all adapters. Without a
selector, `device info` requires exactly one candidate.

Discovery fails if a relevant HID descriptor cannot be inspected rather than
silently excluding a potential adapter. If an unrelated HID device is
inaccessible, use a known path with `--device`; do not widen access to
unrelated devices just to make discovery succeed. Listing checks the OHBP
application usage and Identity report declaration; a candidate is not yet a
fully verified adapter. `device info` validates report declarations against
Identity and reads sequential snapshots, not one atomic adapter-wide snapshot.
Candidate selection, path inspection, opening and validation share a
10-second deadline. Timed-out work and cleanup remain owned until they finish;
the timeout does not cancel platform calls. A library caller can observe late
failures through `HidDiscoveryTimeoutException.Completion`. Avoid reopening
the same adapter while cleanup is pending; process exit can prevent cleanup
from finishing. `HidDiscovery.CandidatePaths` and `HidSession.OpenSelected`
include path access in the deadline. Accessing properties directly on raw
HidSharp devices returned by `HidDiscovery.Candidates` is outside that bound.
USB interface and endpoint properties and physical board identity are not
checked by the bundled backend or CLI. `device info` displays the firmware
version when reported; an unknown version appears as `not reported`. Firmware
version does not establish adapter capabilities or physical identity.

For a library-raised `ManagementCallTimeoutException`, observe
`CallCompletion` and `CleanupCompletion` to detect late failures.
`CleanupCompletion` remains pending until the worker is closed; after a
timeout on an existing session, dispose the session to start cleanup. A
timeout does not cancel a native call or establish that earlier traffic is
absent.

Applications may separately enable `HostSession.EnableUsbMetadataInspection`
before channel I/O with a caller-supplied `IUsbMetadataInspector`. It must
bind read-only OS evidence to the actual open interface and preserve that
binding through Output, or use a backend that rejects Output after a relevant
device change. Invalid or ambiguous evidence is rejected. Unavailable
evidence requires explicit acceptance and is not verification. The library
does not provide a platform inspector, and the bundled backend has not
established the binding needed by a separately inspected OS device.

## Bus I/O limitation

The experimental bus APIs and CLI frontends are present, but the bundled
backend currently rejects every channel Output before sending a report. Its
separate Input and Output workers cannot prove that a response was observed
after the corresponding Output actually began. Enabling unverified bus I/O or
using an operator confirmation does not bypass this safety gate. Read-only
discovery and adapter information remain available. See the
[implementation status](implementation-status.md#output-ordering) for the
required backend guarantee and remaining evidence gaps.

For applications needing stronger coordination, the optional
[cooperative guard](#optional-cooperative-ownership) helps participating
clients coordinate; it does not transfer channel history or prove physical
board identity.

## I²C get, set and transfer

The CLI implements a bounded subset of the shared profile for one-byte,
word and fixed-length block reads; short, byte, word and block writes; and a
single transfer or one write followed by one read to the same address. Every
command requires confirmation unless `-y` is supplied. Options follow the
subcommand and precede the positional operands:

```sh
dotnet run --project OpenHidBus.Cli -- i2cget --device /dev/hidraw5 0 0x50 0x10 w
dotnet run --project OpenHidBus.Cli -- i2cset --device /dev/hidraw5 0 0x50 0x10 0x1234 w
dotnet run --project OpenHidBus.Cli -- i2ctransfer --device /dev/hidraw5 0 w1@0x50 0x10 r2
```

`I2CBUS` is an OpenHIDBus channel, not a Linux bus number. Addresses are
restricted to `0x08..0x77`; numeric values accept decimal or `0x` hexadecimal.
Reads and writes are submitted as one native I²C transaction. A register read
uses a combined write-read; `i2ctransfer` accepts one read, one write, or one
write-read pair to one address. Words use SMBus little-endian byte order.
The default block read length is 32 and block operations are limited to
1–32 bytes. Operations are checked against the selected channel's advertised
read/write limits before Output.

The current INFO clock is used unless `--i2c-rate-hz` supplies an explicit
rate. The operation may prepare that rate when needed. These commands accept
the shared version-1 JSON board configuration with `--config FILE`. A saved
I²C rate is used only with `--confirm-board`; an explicit `--i2c-rate-hz`
overrides it. The configuration's `device` value must match the selected
adapter and never selects an adapter implicitly: continue to pass `--device`
when multiple candidates exist. `--no-external-selects CHANNEL` declarations
are validated against the adapter's advertised SPI channels. `--confirm-board`
without a saved setting has no effect; `-y` only skips the operation prompt
and does not replace board confirmation.

Successful reads print `0xNN` bytes; successful words print `0xNNNN`.
Validated failed responses print only the reliable read-byte prefix and
report peer status and reliable counts on stderr. A missing response or
transport failure is reported as potentially unknown completion. Submitted
work is not canceled, retried, split or reset automatically. Ctrl+C is
recorded while the single bounded operation finishes reconciliation; it does
not imply that the bus operation was undone. Unverified prior session history
means even a successful-looking result may be stale. These commands have only
been exercised with fake-backed tests, not on physical bus hardware.

## I²C address scan

Only scan a bus when its attached peripherals tolerate address probes. Probes
can change target state; a read-direction probe can leave SDA held low. The
channel and scan range below are examples, not evidence that your board is
safe to probe:

```sh
dotnet run --project OpenHidBus.Cli -- i2cdetect --device /dev/hidraw5 0
```

The command asks for confirmation; `-y` skips the prompt. `0` is an OHBP I²C
channel, not a Linux bus number. It uses write-direction probes over
`0x08..0x77` by default. `--start-address` and `--end-address` narrow the
range; `--probe-mode read` chooses read-direction probes. The adapter must
advertise the selected probe capability. `--i2c-rate-hz` explicitly changes
the clock; otherwise the validated current clock is used. `i2cdetect` and the
single-operation commands use the shared board-configuration parser.

The grid shows an address for ACK, `--` for NACK and `??` for an address
without a confirmed result. A scan stops on failure or interruption without
retrying; an unanswered probe may have executed. On interruption it finishes
tracking the in-progress probe before stopping, so it may not exit immediately.
If stdout fails, scanning stops and stderr reports the number of accepted
probe results and the last known peer status; no probe is retried.
Exits are 0 for success, 1 for a device, transport or declined-confirmation
failure, 2 for invalid arguments and 130 for interruption. See
`i2cdetect --help` for its board-configuration options.

## SPI exchange and reset

`spidev_test` sends one full-duplex exchange. It requires the complete
board-wide active-high select mask and a declaration that the channel has no
external selects. These example values are not evidence that your board is
safe:

```sh
dotnet run --project OpenHidBus.Cli -- spidev_test --device /dev/hidraw5 --channel 0 --cs 0 --spi-cs-polarity-mask 0 --no-external-selects 0 -p '\x9f\x00'
```

The command confirms before exchanging unless `-y` is supplied. `--mode`
or `-H`/`-O` selects the mode; `-L` selects bit order and `-C` asserts
active-high polarity, which must agree with the board mask. `-s` is an
optional clock ceiling; otherwise the current validated clock is used. It
supports eight-bit words and zero explicitly requested delays, retaining
existing channel delays. `-p` encodes literal text as UTF-8 and `\xHH`
escapes as bytes. Saved SPI board settings require `--confirm-board`; `-y`
does not replace it.

`device reset [--device PATH] [--timeout SECONDS] [-y]` requests one firmware
reset, for example:

```sh
dotnet run --project OpenHidBus.Cli -- device reset --device /dev/hidraw5
```

The default return timeout is five seconds. The command checks the
returning identity and fresh `Ready` status; a changed session ID alone is not
confirmation. `-y` asserts that no earlier reset can arrive, no other program
uses the adapter, and reset is safe for the entire board, including unopened
SPI channels and externally driven selects. The CLI does not coordinate these
assurances across invocations. If acceptance or restart is uncertain, it
does not retry and reports that manual intervention is required before waiting
for pending recovery or cleanup, which can take indefinitely. Check or reconnect
the adapter only when safe for the board; a timed-out write may still execute.
Before subsequent bus work, exclude old host-buffered traffic and reassess board
safety. A reset does not undo peripheral activity. The bundled reset path and
SPI bus operations have not been validated on hardware.

## .NET device compatibility

`OpenHidBusI2c.Open(session, settings, frequencyHz)` returns a synchronous
`System.Device.I2c.I2cDevice`. `BusId` selects a channel of the explicitly
opened session, not a Linux bus number. It supports non-reserved seven-bit
addresses and preserves `WriteRead` as one combined transaction. The caller
owns the session; disposing the returned device closes only its channel
handle. `OpenHidBusI2cException.Result` retains known peer status, progress
and INFO-check errors. This is a bounded compatibility subset, not a
drop-in implementation or a hardware conformance claim.

`OpenHidBusSpi.Open(session, settings, safety)` returns a synchronous
`SpiDevice` with automatic chip select. `BusId` is a channel of the supplied
session. `OpenHidBusSpiSafety` requires a trusted board-wide polarity mask and
an explicit no-external-selects assertion; the selected line's active state
must match the mask. Only eight-bit, four-wire transfers with zero configured
delays are supported. Each read, write or equal-length full-duplex transfer
uses one select interval. Settings are snapshotted at open, and the requested
clock frequency is a ceiling. `ActualClockFrequencyHz` reports the last
confirmed rate, not necessarily the current channel rate; it is null when
history is unverified. `OpenHidBusSpiException.Result` retains known results
and INFO failures.

Retain the same safety object across all participating sessions and adapters
on the board; creating another object or restarting a process does not carry
its quarantine. It is not a cross-process lock and cannot exclude other
clients. After a physically uncertain outcome it blocks registered adapters
until caller-directed recovery. Clearing it requires an accepted reset,
observed removal and a verified returning session, plus explicit caller
assurances of physical board continuity, exclusion of late old-host traffic,
and restored SPI safety. Matching identity alone proves none of those
assurances. The verified session must have been enabled with that same reset
outcome; after recovery, this safety object accepts only that session, not a
different session with matching identity. Recovery is refused while the
returning channel stream has an operation in progress or has failed.
Recovery is never automatic.

## Native external SPI selection

For a channel with external selects, register a `SpiExternalSelectOwner` with
`HostSession.RegisterExternalSelectOwner` before opening `session.Spi` with
`noExternalSelects: false`. Supply a board-specific
`ISpiExternalSelectCoordinator` and independently confirm that selects are
inactive and disarmed and that earlier work and buffered Output cannot clock
the channel. Retain the same owner across participating handles and sessions;
it cannot coordinate other processes or survive process loss by itself.
Register owners for unopened channels as well when requesting a system reset.

The coordinator prepares selection after configuration and clock checks and
receives the exchange outcome for cleanup. Unverified attribution, `INTERNAL`
and unknown completion do not prove that clocks have stopped. The owner must
use a board-specific safe procedure, not force deselection or retry. A timed-out
preparation can still finish later; its handoff and cleanup remain retained.
Observe `CallbackCompletions` for pending work and failures. Cleanup does not
delay a committed exchange result, but can keep the channel unavailable
indefinitely. Callback code must not re-enter its owning session.

System Reset additionally requires the caller's board-wide authorization and
each registered owner to establish safety throughout reset. Observe
`SystemResetOutcome.LifecycleCompletion` separately from the reset result.
If post-reset assessment fails, `ConfirmExternalSelectRecovery` requires
independent physical safety, old-traffic exclusion and reset-settlement
evidence for every retained owner; it does not retry the reset. The
`System.Device.Spi` adapter and CLI remain automatic-select only.

## Optional cooperative ownership

Applications can acquire a `CooperativeOwnership` guard before opening the
reader, then pass it to `HidSession.Open` or `HostSession.Open`. Every
participating client must use the same persistent lock file for the same
physical resource, in a trusted, stable directory on a local filesystem with
working exclusive locks and durable flushes. Never delete or replace the file
while clients may use it. The CLI does not use this guard.

`Initialize` creates a new guard only with explicit safety assurances;
`Acquire` accepts a cleanly released guard; `Recover` requires the same
assurances for a fenced guard. A guard becomes fenced before use. `Dispose`
releases its lock without clearing that fence. The fence is intended to
survive process termination, subject to filesystem durability; crash and
power-loss behavior has not been verified. Reopening cannot silently clear
an intact fence. `Release` marks it clean
only after its session has closed and the caller attests that operations,
reset, external-select state and old host traffic are resolved. It performs
no reset or physical safety check. An invalid or truncated guard fails closed.

A guard attaches to one session at a time and stays attached until its reader
has finished closing, including deferred cleanup. After it closes,
`AuthorizeHandover` retains the lock and fence and permits one subsequent
session only when the caller independently attests that all four safety
boundaries are satisfied. Each later session requires a new authorization;
a failed open consumes it. This also applies after a reset: do not attest
that a reset is resolved until independent evidence establishes it. Handover
retains only the cooperative ownership lock and fence; it does not transfer
sequence state or other channel state, and it is not a channel-session
handover. Before channel Output, the next session must establish a new
protocol session and a clean host-traffic boundary, as well as satisfy its
reset and board-safety requirements. The guard-aware
`HidSession.OpenAfterSystemReset` overload retains the lock and fence while
rediscovering, including across read-only attempts, and returns a guarded
session. It requires the caller to
establish every ownership-guard assurance before the call; discovery itself
does not establish board continuity, physical safety or exclusion of old
traffic. Channel I/O remains disabled until the required protocol-session
and traffic-boundary checks are satisfied. The implementation's opt-in to
unverified sequence history is outside the current host target.

For an accepted reset, `HidSession.BeginResetRecovery` can rediscover while the
reset boundary is still unresolved. It returns a `ResetRecoverySession` that
exposes only information reads. `Complete` transfers the guarded session
only after the caller attests to board continuity and all recovery
boundaries; it does not enable channel I/O.
Rediscovery returns at its timeout even if discovery, opening or cleanup is
blocked. A `ResetRediscoveryTimeoutException` exposes a `Completion` task
that callers must observe for the late worker's result and cleanup errors;
it can fault with the underlying timeout or another failure. The worker keeps
its reservation and any attached guard until cleanup finishes. Interrupted
waits use `ResetRediscoveryInterruptedException`, which also exposes
`Completion`. Neither exception means an outstanding native call was
cancelled or old traffic was excluded. At most four reset rediscovery workers
can be active per process; further attempts are rejected until capacity is
available.

After process loss, `QuarantinedOwnership.Acquire` locks an existing fenced
guard without clearing it or asserting recovery. `HidDiscovery.OpenQuarantined`
opens a Feature-only inspection under that guard. Close the inspection before
calling `QuarantinedOwnership.Recover` with independently established recovery
assurances and board continuity. The returned guard remains fenced and must be
held while opening a new session. Information reads, matching identity and a
new session alone do not prove that earlier reset or host traffic is resolved.

The lock excludes only clients that use the same
file and cooperate with the locking mechanism; it does not identify a board,
exclude nonparticipants, or prove that prior traffic is absent. Linux
process-lock behavior has only been tested with local software, not hardware;
other platforms and filesystems need independent validation.

## Safety and limitations

- Prevent other software, including WebHID clients, from using the adapter
  concurrently. The optional guard coordinates only participating clients.
- Opening and reading information do not send channel Output or reset the
  adapter. The implementation's unverified-I/O opt-in also sends neither, but
  later bus operations can affect peripherals; that opt-in is outside the
  current host target.
- A new session, matching session ID or successful discovery does not prove
  earlier requests or responses are absent. With unverified history, even a
  successful-looking response may be stale.
- The bundled backend does not establish Input ordering against actual Output
  initiation. A controlled fake demonstrated that the old session path could
  commit a matching early Input after a blocked single-frame write completed.
  The current session rejects all channel Output before registration, so the
  bundled backend cannot produce that result through the current API.
- Bus operations are not automatically retried, split or reset. If completion
  is unknown, check the peripheral before deciding what to do. Follow the
  [shared operating and recovery guidance](../../docs/design/host-architecture.md#normal-operation-and-recovery-guidance);
  reset is appropriate only with the required board-wide safety evidence.
- The bundled backend currently rejects all channel Output. Once a backend
  establishes the required ordering, SPI also requires a trusted board-wide
  polarity mask and either a no-external-selects declaration or the native
  owner coordination described above.

## More documentation

- [Development guide](DEVELOPMENT.md): build, test, implementation and
  contributor guidance.
- [Implementation status](implementation-status.md): architecture mapping,
  feature gaps and verification gaps.
- [Protocol](../../docs/reference/openhidbus-protocol.md) and
  [host reference](../../docs/reference/openhidbus-host.md).
- [Security reporting](../../SECURITY.md) and [contributing](../../CONTRIBUTING.md).

## License

Copyright 2026 Ji Dong. Licensed under [Apache-2.0](../../LICENSE).
