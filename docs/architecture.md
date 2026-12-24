# OpenHIDBus architecture

Design overview, not an implementation inventory. The
[OHBP specification](../spec/openhidbus-protocol.md) owns all field definitions, validation
rules and bus effects. Adapters implement a contract, not a particular SDK.
The current profile covers I²C and SPI; additional interface families require
an explicit protocol revision.

![Proposed OHBP architecture: host CLI tools use a language library, which manages the session, codec and USB HID transport. The adapter dispatches complete transactions through its bus layers; responses return through the same stack.](diagrams/architecture.svg)

## Host layers

The host has two user-facing layers:

1. **Language libraries** provide the Rust, Python and C# APIs. Each owns
   discovery, capabilities, transaction validation, correlation, errors and
   the HID transport backend for its language.
2. **CLI tools** provide familiar, scriptable operations inspired by
   `i2c-tools`. A CLI calls its language library; it does not implement OHBP
   framing, USB HID access or bus semantics independently.

Each adapter has **one** OHBP HID interface. Report ID `0x01` is the
read-only Device Identity Feature report; I²C channel `i` uses report ID
`0x10 + i` and SPI channel `i` uses `0x30 + i` (see the
[allocation table](../spec/openhidbus-protocol.md#report-id-allocation)).
Each channel has independent request state; sessions for independent
controllers can execute bus operations concurrently. The diagram shows one
channel's data path.
Requests and responses use the same report ID. Adapter identity, firmware
and channel counts are in the Device Identity report. Each I²C channel exposes static
capabilities and a coherent snapshot of its clock and controller state via
a read-only Feature report with its own report ID. Feature reads use the
USB control endpoint; clock changes remain ordered with transfers on the
shared interrupt endpoints. SPI uses INFO as a command.

Trade-offs of the single interface: the report ID alone names a channel, so
there is no interface-to-channel mapping to resolve, and an adapter needs
only two interrupt endpoints for up to 16 channels per family. All channels
share one Output size, one Input size and one endpoint pair, so the device
must keep the OUT endpoint serviceable while any channel is busy and
discards Output reports for a busy channel rather than backpressuring them.
An exclusive OS open claims the whole adapter; per-channel ownership between
processes needs one owner or broker that demultiplexes Input reports.

The first reference CLI will be Python, built on the Python host library.
The command model should remain consistent across any later language-specific
front ends. Begin with one tool and shared behavior tests; do not maintain
three separate implementations until there is a concrete need. See the
[proposed CLI contract](cli.md).

Results travel back through the same boundaries. Keep the core codec pure:
given bytes and limits, produce validated fields or a typed error. It
knows neither endpoints nor pins. The HID layer owns report IDs, offsets,
padding and descriptor sizes. A session distinguishes local validation,
transport failure, peer status and unknown completion. Preserve the original
status and partial counts even when mapping to a narrower language API.

## Example lifetime

For a register read the host obtains ownership, confirms identity,
synchronizes if the prior handoff is unknown and
checks combined support, speed and both byte limits. The session assigns
one ID. The device stages the complete request within its advertised
capacity, validates it, and invokes **one** combined controller method.
Only that method owns START through STOP. A read result is buffered before
fragmentation. A timeout waiting for the result is not permission to
reissue the command: even a read can consume a FIFO entry.

## Design choices and costs

| Choice | Trade-off |
| --- | --- |
| Channel configuration | One I²C session per controller avoids redundant clock changes; alternating target speeds may add one exchange per transfer. SPI keeps settings inline |
| One HID interface, one report ID per channel | Two interrupt endpoints for up to 16 channels per family and no interface mapping; channels share report sizes and endpoints, a busy channel's Output is discarded, and OS exclusive open cannot isolate one channel |
| One capability table per channel | Fixed-size I²C discovery bounds storage and the number of rates; SPI INFO may fragment |
| One request per channel | Bounded per-controller state and straightforward ordering, while independent controllers remain concurrent |
| Store before dispatch | Costs RAM proportional to advertised limits; streaming would tie bus timing to host scheduling |
| Numbered, descriptor-sized reports | Framing overhead in exchange for explicit direction and no assumption about API buffer sizes |
| Last-ID rejection | Tiny state, not exactly-once delivery; lost outcomes still require application judgement |

Shared framing costs 19 bytes before the command body at the 64-byte
baseline. I²C transfers fit 39 write bytes or 45 response bytes in one
report. Compacting the envelope might improve larger transfers but changes
the shared I²C/SPI binding, validation and compatibility; it cannot remove
the request/response round trip for small operations. Evaluate it as a
separate revision against measured results, not an I²C-only shortcut.
The I²C recovery barrier stays on the ordered command path. A separate
control-path barrier would require an explicit ordering contract across
endpoints; it is not assumed to fence pending interrupt traffic.

Firmware should size buffers from local limits, not the largest representable
length. Budget request, response, report buffers and driver scratch space
before publishing capabilities. Reject oversize input early. A driver that
cannot preserve repeated START must not advertise combined transfers.
Defer at most one validated operation per channel outside USB callbacks.
Service channels independently and budget cleanup within each deadline.
After an uncertain exchange, do not treat reopening a handle as recovery:
[I²C SYNC](../spec/openhidbus-protocol.md#i2c_sync-0x14) orders recovery
on just that interface. Drain Input concurrently with the SYNC write so
an unread result cannot block recovery. SPI still requires the
[adapter reset barrier](../spec/openhidbus-protocol.md#ownership-timing-and-recovery).

## Portability boundaries

Host backends handle enumeration, permissions, ownership and API-specific
report prefixes. Test those separately on Windows, Linux and macOS. Do not
assume an exclusive open, identical timeout behaviour or universal access
to raw descriptors. If sizes or ownership cannot be established reliably,
report that limitation rather than guessing. USB identity is not a trust
boundary; opening a device can grant physical bus access.

The [Rust](../host/rust/README.md), [Python](../host/python/README.md)
and [.NET](../host/dotnet/README.md) plans share [fixtures](../tests/conformance/README.md),
not a mandatory runtime. The [reference board](../firmware/rp2040/README.md)
is one possible binding. A second independent implementation is a better
check of ambiguity than round-tripping one codec against itself.
