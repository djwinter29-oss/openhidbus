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

Each adapter has a management HID interface for logical page `0x00` and a
separate HID interface for each independently usable bus controller. The
management Feature report maps logical I²C pages `0x10..0x1F` and SPI pages
`0x30..0x3F` to USB interface numbers. Each interface has independent
request state; sessions for independent controllers can execute bus
operations concurrently. The diagram shows a controller data path; the
separate management interface is not pictured.
Requests and responses stay on the same logical page and HID interface.
Adapter identity and firmware are on management; each bus interface
provides its own INFO and transfer commands.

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

For a register read the host obtains ownership, confirms identity and
checks combined support, speed and both byte limits. The session assigns
one ID. The device stages the complete request within its advertised
capacity, validates it, and invokes **one** combined controller method.
Only that method owns START through STOP. A read result is buffered before
fragmentation. A timeout waiting for the result is not permission to
reissue the command: even a read can consume a FIFO entry.

## Design choices and costs

| Choice | Trade-off |
| --- | --- |
| Inline configuration | A few repeated bytes instead of stale state or races between configure and transfer calls |
| Management and controller interfaces | An additional HID interface and interrupt IN endpoint; adapter-wide Feature report discovery without scanning bus targets |
| One INFO table per channel | Cache exact rates and limits for the session; larger tables fragment instead of requiring one round trip per speed |
| One request per interface | Bounded per-controller state and straightforward ordering, while independent controllers remain concurrent |
| Store before dispatch | Costs RAM proportional to advertised limits; streaming would tie bus timing to host scheduling |
| Numbered, descriptor-sized reports | Framing overhead in exchange for explicit direction and no assumption about API buffer sizes |
| Last-ID rejection | Tiny state, not exactly-once delivery; lost outcomes still require application judgement |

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
