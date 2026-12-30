# Pico firmware implementation status

The [firmware README](README.md) is the source for board
configuration, supported operations and build instructions. The following
mapping is an implementation snapshot, **not** evidence that the target
architecture or protocol is fully implemented:

| Logical responsibility | Current implementation |
| --- | --- |
| Startup and scheduling | [`main.c`](src/main.c) initializes the board and starts FreeRTOS. A statically allocated USB-owner task (priority idle + 2, pinned to core 1) starts the USB backend, which resets the USB controller for 100 ms before initializing TinyUSB. Startup halts if a task cannot be created. |
| USB owner and session | [`usb_owner.c`](src/app/usb/usb_owner.c) builds Identity, handles System Reset, admits Output, schedules Input fairly across channels and handles lifecycle events. It reaches the USB stack only through the [USB abstraction](src/app/usb/usb_backend.h); the [TinyUSB backend](src/integration/tinyusb/tinyusb_backend.c) owns the stack callbacks, [descriptors](src/integration/tinyusb/usb_descriptors.c) and Output decoding. Framing, validation and session IDs are in [`src/protocol/`](src/protocol). One I²C and one SPI channel are advertised from [`capabilities.h`](src/config/capabilities.h). |
| Channel execution | [`channel_tasks.c`](src/app/channel/channel_tasks.c) runs one statically allocated task per channel (priority idle + 1). Each task takes an immutable request copy, validates and executes it through the [I²C](src/app/channel/i2c_channel.c) or [SPI](src/app/channel/spi_channel.c) channel module, and commits the response with its state, settings and counters in one critical section. |
| Bus execution | Channel modules call the [I²C](src/platform/i2c_bus.h) and [SPI](src/platform/spi_bus.h) platform bus interfaces: register-level I²C controller messages with an operation cutoff, which keep the controller's abort reason and confirm bus release, and the blocking SDK SPI exchange. The [GPIO driver](src/drivers/i2c/i2c_probe.c) implements the advertised write-direction I²C probe; its electrical behavior is hardware-unvalidated. |
| Platform and configuration | Apart from the TinyUSB backend, [`src/platform/`](src/platform) is the only code that calls the Pico SDK: board start-up, bus access, time, session storage, randomness and restart. [`src/config/`](src/config) holds capabilities and the shared Pico and Pico 2 wiring. |
| Vendor SDK and USB stack | The Pico SDK supplies hardware facilities for RP2040 and RP2350; TinyUSB supplies the device stack. They are separate from the protocol and FreeRTOS kernel, although their integration depends on the selected platform. |
| FreeRTOS runtime | The build integrates the pinned FreeRTOS kernel and selects a port for the target. [`FreeRTOSConfig.h`](src/integration/freertos/FreeRTOSConfig.h) configures the runtime; its presence alone does not establish deadline or concurrency guarantees. |

## Implemented architecture behavior

- **Handoff and fencing.** The USB owner records the acceptance time of each
  complete request. A channel task takes a copy only while the gate is open
  (no reboot or suspend) and no earlier work is executing. Each session or
  disconnect advances a per-channel generation; a response from an older
  generation is discarded, and new work waits until the old operation ends.
- **Deadlines.** Each operation's cutoff is measured from acceptance minus a
  reserve. If the cutoff passes before execution, or the probe finds the
  controller active, the channel returns `RESOURCE_BUSY` without touching the
  bus. Suspend extends the budget only of a request that has not started.
- **Atomic commit.** State, clock settings, byte counts and fault counts are
  published only with the response. A reset echo publishes its controls and
  state together when execution starts.
- **Sessions.** A mount starts a new session ID derived from a value in
  watchdog scratch register 0, or from a random seed when that value is
  absent or invalid. Old work still executing at cutover leaves the channel
  in state 1 until it ends; only its safety outcome is applied.
- **Transport restriction.** If an Input report cannot be armed after the
  endpoint reported ready, that channel is restricted: its partial message,
  pending request and unsent response are discarded, later Output for it is
  counted as discarded, and it remains in state 1 until the next session.
- **Inhibited reset.** A channel reset of an inhibited channel is accepted only
  when the channel recorded a safe outcome. SDK failures and timeouts record
  an unsafe outcome and inhibit the channel with `INTERNAL`.
- **System Reset.** Acceptance sets the reboot latch, closes the channel gate
  and arms a 500 ms watchdog escalation. The USB owner waits up to 300 ms for
  executing work to end, detaches from USB and reboots. Later Output, other
  than a further reset, is dropped without counting.

## Remaining gaps

These are implementation gaps or unverified properties, not changes to the
protocol:

- TinyUSB invokes the Feature SET_REPORT callback after the status stage, so
  the firmware cannot reject an invalid System Reset payload before
  acceptance or stall later reset writes.
- TinyUSB does not expose out-of-order Output detection; Input arm failure is
  the only transport-restriction trigger. An Input frame already armed at
  the endpoint cannot be withdrawn.
- The SDK `_until` I²C timeout does not establish STOP or line release, and the
  SDK SPI exchange has no timeout; it is bounded only by its clock count.
- An operation already executing continues during suspend.
- The I²C transaction count is published before the controller starts, so it
  can overcount a failure that occurs before START.
- A combined-transfer timeout or an unconfirmed bus release returns
  `INTERNAL` and inhibits the channel; no bounded controller abort is
  implemented, so `BUS_TIMEOUT` is not reported for transfers.
- Watchdog scratch storage is a candidate session-ID store. Whether it
  survives a RUN-pin reset or power cycle has not been verified.
- No liveness watchdog runs during normal operation; the watchdog only
  escalates an accepted System Reset. Hung firmware therefore needs a RUN-pin
  reset or power cycle; neither a host request nor a USB reset can restart it.
  A liveness watchdog can be added if needed; its restart must detach and
  reattach like a requested reboot.
- The board has no shared-hardware event sources that require unsafe-event
  handling.

The firmware validates I²C and SPI requests before channel-state rejection
and checks I²C clock representability before changing the controller. Controller
aborts map to `ADDRESS_NACK`, `DATA_NACK`, `ARBITRATION_LOST` or `BUS_ERROR`
only after the controller has released the bus; these leave the channel
Ready. A NACKed read address after a successful write reports the full write
count. The controller is reset after each GPIO probe, because on a Pico 2 it
was observed to leave the next queued command unstarted otherwise. I²C
short writes return confirmed progress without starting a combined read, and
failed reads do not expose an unknown buffer prefix. The GPIO probe attempts
STOP after a post-START failure within a separate cleanup budget unless
arbitration was lost; its physical waveform and timing remain unverified. A
short SPI completion, if one is reported, returns unknown write progress and
zero unverified read bytes. SPI clock selection considers all controller
divider combinations, and INFO advertises the highest selected nominal rate at
or below 1 MHz. Those rates and the controller programming remain
hardware-unverified.

## Baseline storage and timing estimates

In this snapshot, each channel reserves 256 bytes each for its admitted
request, its task-private request copy, the task-private response and the
published response. The SPI transfer arrays total 492 bytes. The USB task
reserves 1,024 32-bit stack entries and each channel task 512. These are only
part of the RAM budget: task control blocks, transport buffers, SDK state and
worst-case stack depth must also fit; stack high-water marks have not been
measured. At the advertised minimum rates, the
nominal maximum combined I²C transfer uses 993 clock units, or 39.72 ms at
25 kHz, and the maximum SPI exchange takes 98.4 ms at 20 kHz with no requested
delays. These calculations are not measurements or deadline guarantees.

## Verification status

The host-native Ceedling tests exercise channel-buffer handoff, generation
fencing, transport restriction, suspend budget exclusion, session-ID
derivation, request validation, I²C clock preflight, I²C transfer status mapping, the GPIO probe model and HID output decoding,
and a separate check inspects the HID descriptor. They do not establish device
conformance, electrical timing or safe recovery. The
[current conformance plan](../docs/reference/openhidbus-conformance.md) describes
scenarios to execute; the [historical corpus](../tests/conformance/README.md)
is not current-contract evidence. Hardware claims require recorded tests with
the relevant board, target, host and bus instrumentation.

