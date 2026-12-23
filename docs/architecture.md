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

Each discovered HID interface represents one independently usable physical
bus controller. A physical adapter may therefore appear as several controller
interfaces. A library session allows one request at a time on its interface,
while sessions for independent controllers can execute bus operations
concurrently.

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
| Discrete nominal speeds by index | Extra discovery traffic instead of ambiguous rounding; rediscover after reset |
| One request per interface | Bounded per-controller state and straightforward ordering, while independent controllers remain concurrent |
| Store before dispatch | Costs RAM proportional to advertised limits; streaming would tie bus timing to host scheduling |
| Numbered, descriptor-sized reports | Framing overhead in exchange for explicit direction and no assumption about API buffer sizes |
| Last-ID rejection | Tiny state, not exactly-once delivery; lost outcomes still require application judgement |

Firmware should size buffers from local limits, not the largest representable
length. Budget request, response, report buffers and driver scratch space
before publishing capabilities. Reject oversize input early. A driver that
cannot preserve repeated START must not advertise combined transfers.
If keeping USB responsive requires deferred work, queue a single validated
operation outside the USB callback and enforce the execution deadline there.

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
