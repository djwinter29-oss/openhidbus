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
an independent volatile [I²C configuration](../../spec/openhidbus-protocol.md#i²c-channel-configuration)
per controller. Initialize its clock from board policy, not a host default;
report payload capacity without exposing a resize operation. Keep
selects inactive at startup; document pin assignments, voltage levels,
pull-ups and recovery policy per board. Validate repeated START, final
NACK, SPI edges and disconnect cleanup with captured traces before making
hardware claims. See the [architecture](../../docs/architecture.md).

Budget one HID interface with one interrupt IN/OUT pair for all channels
and independent transfer state per active channel. Route Output reports by
report ID to the channel dispatcher without stalling the shared OUT endpoint
while a channel is busy, and interleave channel Input reports fairly.
Generate the Device Identity and I²C Feature reports from board tables and
build metadata. Snapshot
the selected channel's committed clock, controller state and
`reset_epoch` atomically, and sample `line_state` from the SDA and SCL pins.
Set `topology` and `stretch_ms` from the board table; the general-purpose
reference board documents `topology` 1 as its default. Advertise
`stretch_ms` 0 unless SCL-low periods can be timed within the tolerance.
Document the physical bus topology separately from monitoring capability.
Publish a complete snapshot without blocking the USB callback on a bus
lock. Route GET_REPORT by type and report ID, independently of the
command dispatcher. Use nonblocking controller work so waiting for SCL on
one channel does not stall another. Reserve abort time within each deadline,
and invalidate pending callbacks on reset before accepting new requests.
Complete an I²C channel reset Feature write immediately: publish state 2
and drop that channel's undispatched Output reports, then let the
channel's dispatcher abort, fence late completions, and withdraw or finish
sending any queued Input before publishing the new `reset_epoch`. Do not
block in the USB callback, reset other controllers or issue bus clocks
other than the abort STOP and a requested bus clear. Perform a bus clear
with the controller released, pulsing SCL as an open-drain GPIO.
Map controller failures using the [I²C bus rules](../../spec/openhidbus-protocol.md#i²c-bus-rules).
Preserve unknown progress when the driver cannot reliably report it.
Use the [shared I²C payload buffer lifecycle](../../spec/openhidbus-protocol.md#shared-i²c-payload-buffer-non-normative)
per channel where the controller permits it. Verify with nonzero write data
and a simulated short read that neither stale bytes nor zero fill escape
as a successful response.
Measure USB round trips, sustained payload rate and actual bus clocks
separately, including simultaneous traffic on independent controllers.
