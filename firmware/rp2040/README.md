# RP2040 / RP2350 reference firmware plan

This directory covers both families because they can share the Pico SDK
integration. There is no build or flashable firmware yet.

| Layer | Responsibility | Hardware-free substitute |
| --- | --- | --- |
| USB HID | TinyUSB descriptors, interrupt reports and reset callbacks | In-memory report queues |
| Framing | Bounded assembly, offsets, padding, deadlines and slicing | Synthetic reports and virtual clock |
| Command processing | Portable core decoding, capability checks, dispatch and results | Golden request/response pairs |
| Bus abstraction | Complete I²C write/read/combined and SPI exchange with deadlines and progress | Recording controller with scripted failures |
| Drivers | Pico SDK hardware controllers, clocks, pin mapping and safe deselection | Board tests required for electrical behaviour |

Keep SDK types out of the middle three layers. Derive advertised settings
from board wiring, achievable clocks, memory and driver guarantees. Keep
selects inactive at startup; document pin assignments, voltage levels,
pull-ups and recovery policy per board. Validate repeated START, final
NACK, SPI edges and disconnect cleanup with captured traces before making
hardware claims. See the [architecture](../../docs/architecture.md).
