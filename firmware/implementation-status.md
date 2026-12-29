# Pico firmware implementation status

The [firmware README](README.md) is the source for board
configuration, supported operations and build instructions. The following
mapping is an implementation snapshot, **not** evidence that the target
architecture or protocol is fully implemented:

| Logical responsibility | Current implementation |
| --- | --- |
| Startup and scheduling | [`main.c`](src/main.c) initializes the board and starts FreeRTOS. One statically allocated USB-owner task initializes TinyUSB after a 100 ms USB-controller reset interval. |
| USB, session and channels | [`src/app/usb/`](src/app/usb) contains the descriptor, HID handling, session/channel state, separate bounded request and response buffers, framing and request dispatch. It calls TinyUSB directly rather than through the proposed USB abstraction. One I²C and one SPI channel are advertised. |
| Bus execution | The USB-owner task calls synchronous Pico SDK I²C/SPI functions. An additional [GPIO driver](src/drivers/i2c/i2c_probe.c) implements the advertised write-direction I²C probe; its electrical behavior is hardware-unvalidated. |
| Platform and configuration | [`src/platform/`](src/platform) initializes controllers and pins; [`src/config/`](src/config) selects the shared Pico and Pico 2 board wiring. SDK calls are also present in the USB-owner task, so the proposed boundary is not yet complete. |
| Vendor SDK and USB stack | The Pico SDK supplies hardware facilities for RP2040 and RP2350; TinyUSB supplies the device stack. They are separate from the protocol and FreeRTOS kernel, although their integration depends on the selected platform. |
| FreeRTOS runtime | The build integrates the pinned FreeRTOS kernel and selects a port for the target. [`FreeRTOSConfig.h`](src/integration/freertos/FreeRTOSConfig.h) configures the runtime; its presence alone does not establish deadline or concurrency guarantees. |

The present single-task synchronous dispatch does not implement the target's
per-channel tasks or isolate USB servicing or the other channel from a
blocking bus operation, so the target's responsiveness,
concurrency and deadline properties are not established. The current session
counter is initialized in ordinary firmware state, rather than a demonstrated
reset-surviving store. Suspend callbacks do not implement the target's
preservation or abort handling. System Reset currently starts a watchdog reboot
from the [HID callback](src/app/usb/usb_task.c). Once that
callback sets the reboot flag, the USB owner no longer dispatches queued
channel requests; [host-native tests](tests/test_channel_buffer.c)
cover the dispatch gate. Further reset callbacks do not restart the watchdog
delay; [validation tests](tests/test_request_validation.c)
cover that gate. This does not establish status-stage ordering,
in-flight cleanup, endpoint fencing or detach guarantees. These are
implementation gaps or unverified properties, not changes to the protocol.
The firmware now validates I²C and SPI requests before channel-state rejection
and checks I²C clock representability before changing the controller. These
focused changes do not establish the remaining timing, bus or lifecycle
guarantees. I²C short writes now return confirmed progress without starting a
combined read, and failed reads do not expose an unknown buffer prefix. The
channel is inhibited with `INTERNAL` on these failures because safe cleanup has
not been established. Inhibited channel reset is rejected because this board
backend cannot establish that recovery is safe. The GPIO probe attempts STOP
after a post-START failure within a separate cleanup budget unless arbitration
was lost; its physical waveform and timing remain unverified. A short SPI
completion, if one is reported, returns unknown write progress and zero
unverified read bytes. SPI clock selection considers all controller divider
combinations and INFO advertises the highest selected nominal rate at or below
1 MHz for the peripheral clock. Those rates and the controller programming
remain hardware-unverified. The blocking SDK paths still lack demonstrated operation
deadlines or hardware evidence of line release. I²C transaction counting
currently precedes the SDK call rather than confirmed START and can overcount a
failure before START.

## Baseline storage and timing estimates

In this snapshot, the two channels reserve 256 request bytes and 256
response bytes each, the SPI transfer arrays total 492 bytes, and the USB task
reserves 1,024 32-bit stack entries. These are only part of the RAM budget:
task control blocks, transport buffers, SDK state, additional channel stacks
and worst-case overlap must also fit. At the advertised minimum rates, the
nominal maximum combined I²C transfer uses 993 clock units, or 39.72 ms at
25 kHz, and the maximum SPI exchange takes 98.4 ms at 20 kHz with no requested
delays. These calculations are not measurements or deadline guarantees.

In the inspected TinyUSB SDK, the HID SET_REPORT callback runs after the
status stage and cannot reject an invalid payload before acceptance by itself.

## Verification status

The existing host-native tests exercise per-channel buffers, request
validation, I²C clock preflight, the GPIO probe model and HID output decoding,
and a separate check inspects the HID descriptor. They do not establish device
conformance, electrical timing or safe recovery. The
[current conformance plan](../docs/reference/openhidbus-conformance.md) describes
scenarios to execute; the [historical corpus](../tests/conformance/README.md)
is not current-contract evidence. Hardware claims require recorded tests with
the relevant board, target, host and bus instrumentation.

