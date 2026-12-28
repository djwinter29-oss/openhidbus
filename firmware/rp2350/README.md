# RP2350 Pico 2 reference firmware

This is an early, hardware-unvalidated OHBP firmware baseline for the
non-wireless Raspberry Pi Pico 2 (`PICO_BOARD=pico2`). It exposes one I²C
channel and one SPI channel over a single USB HID interface. It is not a
released or fully conformant implementation of the current OHBP protocol.

## Board wiring

The firmware uses these Pico 2 GPIOs:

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
  write-read transfers, with a 25 kHz–1 MHz selectable clock.
- The default build does not advertise address-only probes. An experimental
  GPIO-driven write-direction probe can be enabled for validation; read-direction
  probes remain unsupported. The Pico SDK I²C controller API cannot send a
  zero-byte transfer.
- SPI uses `spi0` on GP16/GP18/GP19 and two chip selects on GP17/GP21. It
  supports modes 0–3, MSB-first transfers, full and half duplex, and
  20 kHz–1 MHz selectable clocks.
- SPI selects are fixed active-low. `SET_CONFIG` accepts only the fixed
  configuration; configurable polarity, delays and three-wire mode are not
  advertised.
- Both channels advertise a 256-byte maximum message and a 100 ms I²C / 250 ms
  SPI processing limit.
- The USB report descriptor and TinyUSB callbacks use 64-byte OHBP reports
  (one report-ID byte plus 63 report-data bytes).

The firmware uses synchronous Pico SDK bus calls. It has not been validated
against peripherals, USB hosts, timing limits, disconnects, or the shared
conformance suite. In particular, do not treat successful compilation or
enumeration as evidence of electrical safety or full protocol conformance.

## Build

From the repository root, with the Pico SDK installed:

```sh
PICO_SDK_PATH=/path/to/pico-sdk cmake -S firmware/rp2350 \
  -B firmware/rp2350/build -DPICO_BOARD=pico2 -G Ninja
cmake --build firmware/rp2350/build
```

For experimental `i2cdetect` validation, add
`-DOHBP_EXPERIMENTAL_GPIO_PROBE=ON` to the configure command. This advertises
write-direction probes, but the waveform, timing, clock stretching, fault
handling and safe cleanup have not been verified on hardware. Use only a
known-safe test bus and a logic analyzer; do not treat it as production-ready.

Run the host-native tests separately. When Python 3 is available, they also
check the firmware HID report descriptor against the protocol:

```sh
cmake -S firmware/rp2350/tests -B /tmp/openhidbus-probe-tests
cmake --build /tmp/openhidbus-probe-tests
ctest --test-dir /tmp/openhidbus-probe-tests --output-on-failure
```

For each known ACK and NACK address, verify on the analyzer that exactly one
START, eight address/direction bits, one ACK/NACK bit and one STOP occur, with
no data byte. Also verify the actual SCL rate, clock stretching and line release
on timeout. Do not scan devices that may react to address probes.

## Flash over USB

The simplest route is the Pico 2 BOOTSEL drive:

1. Hold **BOOTSEL** while connecting the Pico 2's USB data port to the
   computer. This is the target board's USB port, not the Debug Probe's USB
   cable.
2. Release BOOTSEL when the `RP2350` drive appears.
3. Copy `firmware/rp2350/build/openhidbus_rp2350.uf2` to that drive and wait
   for it to disconnect/reboot.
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

Use the Debug Probe with an OpenOCD build that includes `target/rp2350.cfg`:

```sh
openocd -f interface/cmsis-dap.cfg -f target/raspberrypi/rp2350.cfg \
  -c 'adapter speed 1000' \
  -c 'program firmware/rp2350/build/openhidbus_rp2350.elf verify reset exit'
```

The RF stack is not initialized and no wireless interface is advertised.
