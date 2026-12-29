# OpenHIDBus architecture

Design overview, not an implementation inventory. The
[OHBP specification](../reference/openhidbus-protocol.md) owns all field definitions, validation
rules and bus effects. Adapters implement a contract, not a particular SDK.
The current profile covers I²C and SPI; additional interface families require
an explicit protocol revision.

The [I²C transfer](../reference/openhidbus-protocol.md#i²c-transfer) includes
optional count-prefixed reads and read-direction probes within these same
layers, reports and transaction boundaries. It does not introduce a general
message-list engine. Specification support is separate from implementation
support.

The protocol, host libraries and device firmware are developed and released
together under the [release policy](../../README.md#release-policy). Earlier
OpenHIDBus releases are not a backward-compatibility target.

![Proposed OHBP architecture: host CLI tools use a language library, which manages the session, codec and HID or direct USB backend. The adapter dispatches complete transactions through its bus layers; responses return through the same stack.](../diagrams/architecture.svg)

## Host layers

The host has two user-facing layers:

1. **Language libraries** provide the Rust, Python and C# APIs. Each owns
   discovery, capabilities, transaction validation, correlation, errors and
   integration with a HID or direct USB backend for its language.
2. **CLI tools** provide familiar, scriptable operations inspired by
   `i2c-tools`. A CLI calls its language library; it does not implement OHBP
   framing, USB access or bus semantics independently.

The [shared host architecture](host-architecture.md) describes the common
library responsibilities for Python, .NET and Rust. Its
[operating policy](host-architecture.md#normal-operation-and-recovery-guidance)
uses validated current settings by default and requires actionable, safe
recovery guidance for faults without automatic reset or replay.
The [device architecture](device-architecture.md) describes adapter
responsibilities and the boundary between the protocol and vendor-specific
hardware and firmware choices.

Each adapter has **one** OHBP HID interface. Report ID `0x01` is the
read-only Device Identity Feature report; I²C channel `i` uses Feature
report `0x20 + 2i` and data report `0x21 + 2i`, and SPI channel `i` uses
`0x40 + 2i` and `0x41 + 2i` (see the
[allocation table](../reference/openhidbus-protocol.md#report-ids)).
Each channel has independent request state; sessions for independent
controllers can execute bus operations concurrently. The diagram shows one
channel's data path.
Requests and responses use the same data report ID. Adapter identity,
firmware and channel counts are in the Device Identity report. Each I²C
and SPI channel exposes capabilities and a coherent snapshot of its clock,
state, session and counters through a read-only INFO Feature report. Clock
and channel-reset operations are commands on that channel's data report. They
therefore follow the same stream ordering as transfers and exchanges.

Trade-offs of the single interface: the report ID alone names a channel, so
there is no interface-to-channel mapping to resolve, and an adapter needs
only two interrupt endpoints for up to 16 channels per family. Each channel
advertises its own message limits, while every report remains 64 bytes. All
channels share one endpoint pair, so the device must keep the OUT endpoint
serviceable while any channel is busy and discards Output reports for a busy
channel rather than backpressuring them.
One application session owns the whole adapter. The user must prevent other
instances or software, including WebHID clients, from accessing its interface
while it is in use. The library cannot control independent HID clients.

The reference CLI is Python, built on the Python host library. The
[CLI design](host-architecture.md#host-command-line-tools) specifies a common
command syntax for Python, .NET and Rust front ends, using
`i2c-tools` and `spidev_test` as references with explicit OpenHIDBus
extensions. Python remains the reference; the other front ends implement
subsets and require shared behavior tests before broader compatibility claims.

Results travel back through the same boundaries. Keep the core codec pure:
it encodes and validates reports, frames and messages without USB or OS
dependencies. The session coordinates framing and routing; the HID or direct
USB backend normalizes API-specific report IDs and carries Feature and
interrupt reports. A session distinguishes local validation,
transport failure, peer status and unknown completion. Preserve the original
status and partial counts even when mapping to a narrower language API.

## Example lifetime

For a register read the host obtains ownership, confirms identity, applies its
chosen history policy, uses the current clock or prepares a requested clock,
and checks combined support and both byte limits. State 3 requires clock
preparation even if its reported rate matches. The host may split a request
over several Output reports.
The device reassembles it, validates it and then performs **one** combined
controller transaction. Only that transaction owns START through STOP. The
response can also span several Input reports. A timeout does not prove what
happened and is not permission to reissue the command: even a read can have
consumed a peripheral FIFO entry.

## Design choices and costs

| Choice | Trade-off |
| --- | --- |
| Channel configuration | One clock per channel, set by a channel-data command, avoids redundant clock changes; alternating target speeds adds a request/response round trip. SPI keeps mode, bit order and select inline but its clock is a channel ceiling |
| One HID interface, one report ID per channel | Two interrupt endpoints for up to 16 channels per family and no interface mapping; channels advertise separate message limits but share 64-byte reports and endpoints, a busy channel's Output is discarded, and OS exclusive open cannot isolate one channel |
| One read-only INFO Feature report per channel | Fixed-size discovery bounds storage and publishes capabilities, clock, state, session and counters. Clock and reset commands use the channel data stream |
| One request per channel | Bounded per-controller state and straightforward ordering, while independent controllers remain concurrent |
| Store before dispatch | Costs RAM proportional to advertised limits; streaming would tie bus timing to host scheduling |
| Numbered, descriptor-sized reports | Framing overhead in exchange for explicit direction and no assumption about API buffer sizes |
| Last-ID rejection | Tiny state, not exactly-once delivery; lost outcomes still require application judgement |

Every report is 64 bytes. A channel-data report uses four bytes for its frame
header, leaving at most 60 message bytes per report. Each message has a
10-byte common header. Therefore, a one-frame I²C request carries up to 50
message-data bytes, while a one-frame SPI request carries up to 49 write-data
bytes because it also carries `fill`. Larger messages are fragmented and
reassembled before dispatch. This adds framing work while avoiding a dependency
on larger transport-specific report sizes. A channel reset is a normal
10-byte channel-data command. The host cannot use that reset as a transport
flush or fence.

Firmware should size buffers from local limits, not the largest representable
length. Budget request, response, report buffers and driver scratch space
before publishing capabilities. Reject oversize input early. A driver that
cannot preserve repeated START must not advertise combined transfers.
Defer at most one validated operation per channel outside USB callbacks.
Service channels independently and budget cleanup within each deadline.
After an uncertain exchange, do not treat reopening a handle as proof of
recovery. A synchronized state-1 channel can use a
[channel reset](../reference/openhidbus-protocol.md#channel-reset). A transport
failure requires a status check and an explicit caller decision before another
operation. Old work or responses can still be mistaken for the new operation;
a new session and exclusion of old traffic provide a stronger boundary.
Some failures cannot be recovered from the host at all; the
[host recovery guidance](../reference/openhidbus-host.md#recovery) says when to
stop and report.

## Portability boundaries

Host backends handle enumeration and API-specific report prefixes and expose
available OS access controls. Test those separately on Windows, Linux and
macOS. Permissions or an exclusive open can help prevent competing access,
but are not universally available or guaranteed. The user remains responsible
for exclusive access. Do not assume identical timeout behaviour or universal
access to raw descriptors. If sizes or ownership cannot be established
reliably, report that limitation rather than guessing. USB identity is not a
trust boundary; opening a device can grant physical bus access.

The [Rust](../../host/rust/README.md), [Python](../../host/python/README.md)
and [.NET](../../host/dotnet/README.md) projects share [fixtures and plans](../../tests/conformance/README.md),
not a mandatory runtime. The historical corpus targets an older protocol;
selected current-contract vectors provide codec-level evidence only. The [reference board](../../firmware/README.md)
is one possible binding. A second independent implementation is a better
check of ambiguity than round-tripping one codec against itself.
