# OpenHIDBus architecture

Design overview, not an implementation inventory. The
[OHBP v1 specification](reference/openhidbus-protocol.md) owns all field definitions, validation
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
read-only Device Identity Feature report; I²C channel `i` uses Feature
report `0x20 + 2i` and data report `0x21 + 2i`, and SPI channel `i` uses
`0x40 + 2i` and `0x41 + 2i` (see the
[allocation table](reference/openhidbus-protocol.md#report-ids)).
Each channel has independent request state; sessions for independent
controllers can execute bus operations concurrently. The diagram shows one
channel's data path.
Requests and responses use the same data report ID. Adapter identity,
firmware and channel counts are in the Device Identity report. Each I²C
and SPI channel exposes static capabilities and a coherent snapshot of its
clock, controller state and reset epoch via its INFO Feature report, which
also accepts clock and reset writes. Feature transfers use the USB control
endpoint; a clock write is accepted only while the channel is Idle, so it
cannot reorder with a transfer on the shared interrupt endpoints.

Trade-offs of the single interface: the report ID alone names a channel, so
there is no interface-to-channel mapping to resolve, and an adapter needs
only two interrupt endpoints for up to 16 channels per family. Each channel
selects its paired Output and Input size; all channels share one endpoint pair, so the device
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

For a register read the host obtains ownership, confirms identity, resets
the channel and drains stale Input, and
checks combined support, clock and both byte limits. The session assigns
one ID bound to the confirmed reset epoch. The device receives the
complete request in one report, validates it, and invokes **one** combined
controller method. Only that method owns START through STOP. The read
result returns in one Input report. A timeout waiting for the result is not permission to
reissue the command: even a read can consume a FIFO entry.

## Design choices and costs

| Choice | Trade-off |
| --- | --- |
| Channel configuration | One clock per channel, written through the INFO Feature report, avoids redundant clock changes; alternating target speeds add one control transfer. SPI keeps mode, bit order and select inline but its clock is a channel ceiling |
| One HID interface, one report ID per channel | Two interrupt endpoints for up to 16 channels per family and no interface mapping; channels choose sizes independently but share endpoints, a busy channel's Output is discarded, and OS exclusive open cannot isolate one channel |
| One INFO Feature report per channel | Fixed-size discovery bounds storage, and the same report carries the clock, reset and state for both families; SPI advertises its committed rate and bounds in Hz, not a rate list |
| One request per channel | Bounded per-controller state and straightforward ordering, while independent controllers remain concurrent |
| Store before dispatch | Costs RAM proportional to advertised limits; streaming would tie bus timing to host scheduling |
| Numbered, descriptor-sized reports | Framing overhead in exchange for explicit direction and no assumption about API buffer sizes |
| Last-ID rejection | Tiny state, not exactly-once delivery; lost outcomes still require application judgement |

The flat I²C data report spends 13 bytes, including the report ID and a
two-byte target address, before the data; the SPI report spends 11. At the
64-byte baseline one report carries up to 51 I²C write or read bytes, or a
53-byte SPI exchange.
There is no fragmentation: a larger transfer needs larger reports, not more
of them, and it cannot remove the request/response round trip for small
operations. The channel reset is a Feature write on the control endpoint;
it does not fence interrupt traffic by itself. The host stops earlier
Output, clears an unfinished multi-packet Output with a reset and a flush,
and drains stale Input around reset.

Firmware should size buffers from local limits, not the largest representable
length. Budget request, response, report buffers and driver scratch space
before publishing capabilities. Reject oversize input early. A driver that
cannot preserve repeated START must not advertise combined transfers.
Defer at most one validated operation per channel outside USB callbacks.
Service channels independently and budget cleanup within each deadline.
After an uncertain exchange, do not treat reopening a handle as recovery:
a [channel reset](reference/openhidbus-protocol.md#channel-reset) recovers
just that I²C or SPI channel; discard its Input reports received before
the reset completes. Some failures cannot be recovered from the host at
all; the [host recovery guidance](reference/openhidbus-host.md#recovery)
say when to stop and report.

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
