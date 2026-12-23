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

Budget one interrupt IN endpoint for management and one interrupt IN/OUT
pair and independent transfer state per active channel. Generate the common
Feature report and channel INFO from board tables and firmware build metadata. Keep
USB callbacks short; use nonblocking controller work so waiting for SCL on
one channel does not stall another. Reserve abort time within each deadline,
and invalidate pending callbacks on reset before accepting new requests.
Handle I²C SYNC in the affected channel's dispatcher, not the bus driver.
Drain prior results and fence late completions before echoing the token;
do not reset other controllers or issue bus clocks for synchronization.
Use the [shared I²C payload buffer lifecycle](../../spec/openhidbus-protocol.md#shared-i²c-payload-buffer-non-normative)
per channel where the controller permits it. Verify with nonzero write data
and a simulated short read that neither stale bytes nor zero fill escape
as a successful response.
Measure USB round trips, sustained payload rate and actual bus clocks
separately, including simultaneous traffic on independent controllers.
