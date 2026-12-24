# Reading the golden exchanges

These are paper examples using the [fixture device](../tests/conformance/README.md),
not instructions to operate an unknown peripheral.

Start with [bus addressing](../spec/openhidbus-protocol.md#addressing-a-bus)
and the [64-byte HID exchanges](../spec/openhidbus-protocol.md#wire-examples).
For readers familiar with the [PicoUart HID Report Reference](https://github.com/djwinter29-oss/PicoUart/blob/main/docs/design/usb/hid-report-reference.md),
both use channel-specific report IDs on one HID interface, but the
assignments and payloads differ: OHBP I²C channel `i` uses Feature
`0x20 + 2i` and data report `0x21 + 2i`, and SPI channel `i` uses Feature
`0x40 + 2i` and data report `0x41 + 2i`. The protocols are not wire-compatible.

## Read two bytes from an I²C register

In `combined-register-read` in the
[corpus](../tests/conformance/ohbp-development.json) `i2c_cases`, after
resetting the channel and checking the `i2c-info` Feature report, one
64-byte Output report `0x21` carries the whole request:

```text
21 | 34 12 | 15 | 50 00   | 01 00 | 02 00 | 10 + 53 zeros
ID | id    | cmd| address | write | read  | register
```

`address` holds the seven-bit address `0x50`; the adapter adds the R/W
bit itself and `write_count` counts only the register byte. It then runs:

```text
START  A0 ACK  10 ACK  repeated START  A1 ACK  AB ACK  CD NACK  STOP
```

Input report `0x21` echoes the ID and `address`, carries status `00` in
the `cmd` byte, repeats both counts and returns `ab cd`.

## Exchange two SPI bytes

In `spi_cases` `spi-two-bytes`, after resetting the channel and checking
the `spi-info` Feature report `0x40`, one Output report `0x41` carries the
exchange at the channel's current clock (`actual_hz` 1000000):

```text
41 | 01 00 | 20 | 00    | 00 | 02 00 | 9f 00 + 55 zeros
ID | id    | cmd| flags | cs | count | transmitted bytes
```

`flags` `00` requests mode 0, MSB first and an active-low select, which
must match what INFO advertises. `02 00` counts bytes, not bits. Select 0
stays asserted for 16 clocks as the host sends `9f 00` and receives
`00 ef`. Input report `0x41` echoes the ID, `flags` and `cs`, carries
status `00` and count 2, and returns `00 ef`; both received bytes belong to
the result.
