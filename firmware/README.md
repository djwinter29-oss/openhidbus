# RP2040 / RP2350 Pico reference firmware

This is an early, hardware-unvalidated OHBP firmware baseline for Raspberry Pi
Pico (`PICO_BOARD=pico`, RP2040) and non-wireless Pico 2
(`PICO_BOARD=pico2`, RP2350). Both targets expose one I²C channel and one SPI
channel over a single USB HID interface. It is not a released or fully
conformant implementation of the current OHBP protocol.
See the [firmware implementation status](implementation-status.md) for the
current mapping and gaps and the
[device architecture](../docs/design/device-architecture.md) for the target.

## Board wiring

The firmware uses the same GPIO assignments on both supported boards:

| Signal | GPIO |
| --- | ---: |
| I²C SDA | GP4 |
| I²C SCL | GP5 |
| SPI0 MISO | GP16 |
| SPI0 CS 0 | GP17 |
| SPI0 SCK | GP18 |
| SPI0 MOSI | GP19 |
| SPI0 CS 1 | GP21 |

Both chip selects are GPIO-driven, fixed active-low, and are driven inactive
when the firmware starts and after each exchange. Connect target grounds and
3.3 V logic only. I²C requires suitable external pull-ups; the weak MCU pull-ups
are enabled but are not a substitute for board-level pull-ups. Check the target
board schematic and peripheral wiring before connecting hardware.

## Implemented baseline

- Device Identity advertises one I²C and one SPI channel.
- I²C uses `i2c0` on GP4/GP5; it supports seven-bit write, read and combined
  write-read transfers. It accepts clock requests from 25 kHz through 1 MHz
  only when the Pico SDK divider produces the exact nominal requested rate,
  without relying on the SDK's truncated integer return value. Rates
  from 1 to 24,999 Hz and requests in the 25 kHz–1 MHz range that the SDK
  cannot produce exactly return `UNSUPPORTED`; zero and rates above 1 MHz
  return `INVALID`.
  A short SDK write reports confirmed progress, does not start a combined
  read, and inhibits the channel with `INTERNAL`: the firmware does not
  establish the required safe state after that failure. Negative SDK results
  likewise inhibit the channel; a negative read exposes no buffer contents
  because the SDK does not report the received prefix. No transfer is retried.
  The blocking SDK calls do not enforce the advertised operation deadline;
  STOP completion and line release have not been independently verified.
  The transaction counter is incremented before the SDK call, rather than at
  confirmed START, so it can overcount a failure before START.
- A GPIO-driven write-direction address probe is always enabled and advertised;
  read-direction probes remain unsupported. The Pico SDK I²C controller API
  cannot send a zero-byte transfer. After a post-START failure it attempts STOP
  within a separate cleanup budget unless arbitration was lost, then releases
  the lines. The GPIO probe is hardware-unvalidated.
- SPI uses `spi0` on GP16/GP18/GP19 and two chip selects on GP17/GP21. It
  supports modes 0–3, MSB-first transfers, full and half duplex, and
  selectable nominal clocks from 20 kHz up to the highest controller rate at
  or below 1 MHz. INFO reports that actual maximum. Clock selection considers
  all controller divider combinations and chooses the highest rate at or below
  the requested ceiling. The rate depends on the peripheral clock; physical
  clock accuracy and timing remain unmeasured.
- SPI selects are fixed active-low. `SET_CONFIG` accepts only the fixed
  configuration; configurable polarity, delays and three-wire mode are not
  advertised. A short SDK exchange returns `INTERNAL` with no unverified read
  data; write progress remains unknown when writes were requested. SPI request
  counts are numeric: a read count above the advertised maximum, including
  `0xffff`, returns `LIMIT` after earlier validation checks.
- Both channels advertise a 256-byte maximum message and a 100 ms I²C / 250 ms
  SPI processing limit.
- The USB report descriptor and TinyUSB callbacks use 64-byte OHBP reports
  (one report-ID byte plus 63 report-data bytes).

The firmware runs a statically allocated FreeRTOS USB-owner task and one task
per channel. At startup it holds the USB controller in reset for 100 ms before
initializing TinyUSB, allowing the host to detect a disconnect after an SWD or
other restart. This is not a recovery action during normal operation. The USB
owner services TinyUSB, admits reports into per-channel buffers and schedules
response reports fairly. Each channel task takes an immutable copy of an
admitted request, executes it with Pico SDK bus calls and commits the response
together with its state and counters, so a slow bus operation on one channel
does not stall USB servicing or the other channel. Sessions and disconnects
fence stale responses; System Reset closes the channels, waits a bounded time
for executing work, detaches and reboots. The
[implementation status](implementation-status.md) lists the remaining gaps.

Inspired by
[PicoUart's per-channel buffers](https://github.com/djwinter29-oss/PicoUart/blob/0652662ddc603772ddc0bba445bb2eee172507ce/docs/design/uart/ring-buffer-design.md),
the buffers isolate channel state and retain response frames until submission.
OHBP uses complete messages rather than PicoUart's overwrite or backpressure
streaming policy, and does not use DMA. The firmware has not been validated
against peripherals, USB hosts, timing limits, disconnects, or the shared
conformance suite. In particular, do not treat successful compilation or
enumeration as evidence of electrical safety or full protocol conformance.

An inhibited channel rejects a channel reset with `CONTROLLER_INHIBITED`
unless it recorded that cleanup was safe; SDK failures and timeouts record an
unsafe outcome. Do not treat reopening the host interface or a reset request
as proof that a stuck bus or peripheral has recovered.

## Firmware layout

The source tree keeps the PicoForge top-level folders and groups files by the
logical responsibilities in the
[device architecture](../docs/design/device-architecture.md). Dependencies
point downward: `app/` uses `protocol/`, `config/` and `platform/`; only
`platform/` and `integration/` call the Pico SDK or TinyUSB.

| Path | Responsibility |
| --- | --- |
| `src/main.c` | Initializes the board, starts the USB owner and runs the scheduler. |
| `src/app/usb/` | USB owner and adapter session: Identity, System Reset, Output admission, fair Input dispatch and lifecycle. `usb_backend.h` is the USB abstraction it uses. |
| `src/app/channel/` | Channel runtime (`channel_tasks.c`) with one task per channel, plus the I²C and SPI execution and INFO logic. |
| `src/protocol/` | SDK-independent protocol rules: wire constants, framing buffers, request validation and session IDs. |
| `src/config/` | `capabilities.h` (the single capability description) and `board_pins.h` (shared Pico and Pico 2 wiring). |
| `src/platform/` | Pico SDK boundary: board start-up, I²C and SPI bus access, time, session storage, randomness and restart. |
| `src/drivers/` | Pure bus algorithms: the GPIO I²C probe, I²C transfer-result mapping, SPI clock selection and SPI progress. |
| `src/integration/tinyusb/` | TinyUSB backend, descriptors, Output report-ID decoding and `tusb_config.h`. |
| `src/integration/freertos/` | `FreeRTOSConfig.h` for the selected FreeRTOS port and static task memory. |

Host-native Ceedling tests under `tests/` mirror the `src/` folders they
cover: `tests/protocol/`, `tests/drivers/` and `tests/integration/tinyusb/`.

The FreeRTOS kernel is pinned to the same revision used by
[PicoForge](https://github.com/djwinter29-oss/PicoForge). The protocol work
remains in the OpenHIDBus application; PicoForge's board-management and storage
services are not included. The build selects the RP2040 or RP2350 FreeRTOS
port from the Pico SDK target.

## Build

From the repository root, with the Pico SDK installed and the FreeRTOS submodule
initialized:

```sh
git submodule update --init --recursive firmware/third_party/FreeRTOS-Kernel
PICO_SDK_PATH=/path/to/pico-sdk tools/firmware/build.sh --board pico
PICO_SDK_PATH=/path/to/pico-sdk tools/firmware/build.sh --board pico2
```

The PicoForge-style wrapper puts all generated files under the repository's
`build/` directory: `build/firmware-pico/` and `build/firmware-pico2/`.
These configurations produce `openhidbus_rp2040.uf2` and
`openhidbus_rp2350.uf2` respectively. Pass `--build-dir` to select another
directory, or configure directly:

```sh
PICO_SDK_PATH=/path/to/pico-sdk cmake -S firmware \
  -B build/firmware-pico -DPICO_BOARD=pico
cmake --build build/firmware-pico
```

Keep separate build directories for the two boards.

The write-direction probe's waveform, timing, clock stretching, fault handling
and safe cleanup have not been verified on hardware. For `i2cdetect`, use only
a known-safe test bus and a logic analyzer; do not treat it as production-ready.

## Unit tests

The firmware's host-native C unit tests use Ceedling 1.1.10 and Unity. Install
Ruby 3+ and Ceedling, then run both Ceedling and the descriptor check from the
repository root:

```sh
gem install ceedling --version 1.1.10 --user-install --no-document
tools/validation/test-firmware.sh
```

The test wrapper puts Ceedling output under `build/ceedling/`. To run only the
Python USB HID report descriptor check from the repository root:

```sh
python3 firmware/tests/integration/tinyusb/test_usb_descriptor.py
```

For each known ACK and NACK address, verify on the analyzer that exactly one
START, eight address/direction bits, one ACK/NACK bit and one STOP occur, with
no data byte. Also verify the actual SCL rate, clock stretching and line release
on timeout. Do not scan devices that may react to address probes.

## Flash over USB

The BOOTSEL drive name and UF2 path depend on the target:

1. Hold **BOOTSEL** while connecting the target board's USB data port to the
   computer. This is the target board's USB port, not the Debug Probe's USB
   cable.
2. For a Pico 2, release BOOTSEL when the `RP2350` drive appears and copy
   `build/firmware-pico2/openhidbus_rp2350.uf2` to it. For a Pico,
   release BOOTSEL when the `RPI-RP2` drive appears and copy
   `build/firmware-pico/openhidbus_rp2040.uf2` to it.
3. Wait for the drive to disconnect and the board to reboot.
4. Inspect the running HID device and descriptor:

   ```sh
   lsusb -d 2e8a:0000 -v
   ```

The descriptor has one HID interface, with Feature reports `0x01`, `0x02`,
`0x20` and `0x40`, plus Input/Output reports `0x21` and `0x41`. Each report is
64 bytes including its report ID. The I²C INFO and SPI INFO reports use HID
usages `0x05` and `0x06`, respectively. If the running descriptor differs,
rebuild and flash the firmware rather than bypassing host validation.

## Flash over SWD

Use the Debug Probe with an RP2350-capable OpenOCD build. Some distribution
packages do not include RP2350 support; Raspberry Pi's OpenOCD fork provides
`target/rp2350.cfg`. `load.sh` builds the image, checks the OpenOCD target
configuration, then programs, verifies, and resets the board:

```sh
PICO_SDK_PATH=/path/to/pico-sdk tools/firmware/load.sh --board pico2 \
  --openocd-exe /path/to/openocd \
  --openocd-scripts /path/to/openocd/tcl

# Pico (RP2040)
PICO_SDK_PATH=/path/to/pico-sdk tools/firmware/load.sh --board pico
```

Pass `--skip-build` to flash an existing ELF without rebuilding, or `--elf` to
select a specific image. The RP2040 target config is `target/rp2040.cfg`.

USB Device Identity and product strings identify the selected MCU. The RF stack
is not initialized and no wireless interface is advertised.
