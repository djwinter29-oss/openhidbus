# Reading the golden exchanges

These are paper examples using the [fixture device](../tests/conformance/README.md),
not instructions to operate an unknown peripheral.

Start with [bus addressing](../spec/openhidbus-protocol.md#addressing-a-bus)
and the [64-byte HID exchanges](../spec/openhidbus-protocol.md#wire-examples).
For readers familiar with the [PicoUart HID Report Reference](https://github.com/djwinter29-oss/PicoUart/blob/main/docs/design/usb/hid-report-reference.md),
both use channel-specific report IDs on one HID interface, but the
assignments and payloads differ: OHBP I²C channel `i` uses report ID
`0x10 + i` and SPI channel `i` uses `0x30 + i`. The protocols are not
wire-compatible.

## Read two bytes from an I²C register

In `combined-register-read` in the [corpus](../tests/conformance/ohbp-development.json),
`34 12` identifies transaction `0x1234`. After verifying the channel clock
in the `i2c-info` Feature report, the seven transfer body bytes are:

```text
50 00  01 00  02 00  10
target | write 1 | read 2 | register
```

At 19 bytes per report, five bytes belong to HID framing. The first report
holds just the 14-byte header. The second starts at offset `0x000e` and
ends in seven padding zeros. Only now can the adapter start the bus:

```text
START  A0 ACK  10 ACK  repeated START  A1 ACK  AB ACK  CD NACK  STOP
```

The response body is `ab cd`. At 64 bytes each direction would need just
one report; the bus trace would be identical.

## Exchange two SPI bytes

In `spi-two-bytes`, the first four body bytes select speed index zero,
mode 0, default flags and select zero. `02 00` counts bytes, not bits.
Select stays low for 16 clocks as the host sends `9f 00` and receives
`00 ef`. Both received bytes belong to the result.
