# OHBP wire examples

> Historical examples for the pre-v1 wire design. They are not v1 vectors or
> evidence of v1 conformance.

These examples are informative. They illustrate the
[OpenHIDBus Protocol (OHBP) specification](reference/openhidbus-protocol.md),
which remains the authority for every layout, value and rule; if an
example appears to conflict with it, the specification wins and the
example is a defect to report.

These examples use an adapter with two I²C and two SPI channels, so
Feature reports `0x20`, `0x22`, `0x40` and `0x42` with data reports one
higher, and 64-byte reports. `+ N zeros` means append exactly N zero
bytes, and `+ 01` appends that one byte. The first byte of every report
is its report ID. In data reports, vertical bars separate the report ID, the fixed fields and `data`.

## One transaction

To read two bytes from register `0x10` of an I²C target at address `0x50`
on I²C channel 0, the host follows the
[channel preparation guidance](reference/openhidbus-host.md#preparing-a-channel): it reads the Device
Identity and the INFO of I²C 0, resets the channel, then sends one
I2C_TRANSFER as Output report `0x21` with `address` `0x50`, `data`
holding register byte `0x10` and a read length of two. The result
arrives as Input report `0x21`.

The adapter performs one complete bus transaction:

```text
START → address 0x50 + write → 0x10 → repeated START
      → address 0x50 + read  → two bytes → STOP
```

The report IDs select the channel; `0x50` selects the peripheral on that
bus. To access `0x50` on I²C 1 instead, use reports `0x22` and `0x23`;
`address` stays `0x50`. See the
[complete encoded exchange](#read-register-0x10-on-i²c-0-address-0x50).

## Discover the adapter

Read Feature report `0x01`. The report describes protocol 0.1, firmware
1.2.3, MCU `RP2040`, board `Pico`, two I²C channels, two SPI channels and
no `device_uid`:

```text
GET_REPORT Feature 01:
01 4f 48 42 50 00 00 00 00 00 00 00 00 00 01 01 02 03
52 50 32 30 34 30 00 00 00 00 00 00 00 00 00 00
50 69 63 6f 00 00 00 00 00 00 00 00 00 00 00 00
02 02 + 12 zeros
```

## Read register 0x10 on I²C 0, address 0x50

Read the INFO of I²C 0, Feature report `0x20`, reset the channel and
poll INFO until the reset completes:

```text
GET_REPORT Feature 20:
20 02 00 20 00 20 00 e8 03 40 00 00 00 00 00 00 00
a0 86 01 00 02 01 + 41 zeros
SET_REPORT Feature 20:
20 00 00 00 00 00 00 00 00 00 00 01 + 52 zeros
GET_REPORT Feature 20:
20 02 02 20 00 20 00 e8 03 40 00 00 00 00 00 00 00
a0 86 01 00 02 01 + 41 zeros
GET_REPORT Feature 20:
20 02 00 20 00 20 00 e8 03 40 00 00 01 00 00 00 00
a0 86 01 00 02 01 + 41 zeros
```

After the report ID `20`, the data bytes describe a channel supporting
write-read and 32 bytes in each direction, with a one-second
`operation_ms` (`e8 03`). `report_size` is 64 (`40 00`); `clock_hz` at
offsets 16–19 gives the current 100 kHz setting (`a0 86 01 00`, 100,000 Hz).
`std_clocks` `02` guarantees 100 kHz,
`topology` `01` is a single-master configuration, and `stretch_ms` is zero. The
second read shows the reset in progress (`controller_state` 2); the third
shows state 0 and `reset_epoch` changed from 0 to 1, so the reset is
complete. The [diagnostic counters](reference/openhidbus-protocol.md)
are still zero. No clock write is needed.

Each transaction ID is `seq` then `epoch`, as described in
[request handling guidance](reference/openhidbus-host.md#sending-requests).
After the reset the confirmed epoch is 1, so the first transaction is
`seq` 1 followed by 32-bit epoch 1 (`01 01 00 00 00`). It writes one register byte, issues a
repeated START and reads two bytes without releasing the bus:

```text
OUT 21 | 01 01 00 00 00 20 50 00 01 00 02 00 | 10 + 50 zeros
IN  21 | 01 01 00 00 00 00 50 00 01 00 02 00 | ab cd + 49 zeros
```

The controller sends `a0 10` on the bus (address `0x50` with R/W 0, then
the register); for the read phase it sends `a1`, the same address with
R/W 1. The response echoes the ID and address, carries status `00` in the
`cmd` byte, repeats both counts and returns the two read bytes.

## Selecting an I²C clock

To run I²C 0 at 400 kHz, write `clock_hz` 400,000 and read INFO back. The
device commits the exact rate or stalls the write; either way, read
back to confirm:

```text
SET_REPORT Feature 20:
20 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 80 1a 06 + 44 zeros
GET_REPORT Feature 20: clock_hz at offset 16 reads 80 1a 06 00
```

## Discover SPI 1

Read Feature report `0x42` (SPI 1 INFO). No peripheral clocks are
generated.

```text
GET_REPORT Feature 42:
42 f1 00 20 00 02 02 e8 03 40 00 00 00 00 00 00 00
80 84 1e 00 20 a1 07 00 00 12 7a 00 + 36 zeros
```

* `features` `f1`: LSB first is available and modes 0 to 3 are
  advertised.
* `controller_state` `00`, `max_exchange` 32 (`20 00`), two selects
  (`02`), and `cs_high` `02`: CS 0 is active-low and CS 1 active-high.
* `operation_ms` 1000 (`e8 03`), `report_size` 64 (`40 00`), `reset` and
  `reset_epoch` 0, `clock_hz` 2,000,000 (`80 84 1e 00`), `min_hz`
  500,000 (`20 a1 07 00`) and `max_hz` 8,000,000 (`00 12 7a 00`).

Reset the channel as for I²C, by writing Feature `42` with `reset` 1 and
reading it until `reset_epoch` changes and the state is 0.

## Selecting an SPI speed

To run SPI 1 at no more than 1.5 MHz, write the ceiling and read it back.
On a controller that can produce 1 MHz and 2 MHz the device commits
1 MHz:

```text
SET_REPORT Feature 42:
42 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 60 e3 16 + 44 zeros
GET_REPORT Feature 42:
42 f1 00 20 00 02 02 e8 03 40 00 00 01 00 00 00 00
40 42 0f 00 20 a1 07 00 00 12 7a 00 + 36 zeros
```

The write carries `clock_hz` 1,500,000 (`60 e3 16 00`); the read-back
shows the committed `clock_hz` 1,000,000 (`40 42 0f 00`). `reset_epoch` is 1 because the channel was
reset after discovery.

## Exchange two bytes on SPI 1, CS 1

The reset confirmed epoch 1, so use `seq` 1 followed by 32-bit epoch 1
(`01 01 00 00 00`), flags `3f` (mode 3, LSB first, active-high, TX and
RX), CS 1 and two data bytes. The response echoes `flags` and `cs` and
contains `00 ef` in receive order.

```text
OUT 43 | 01 01 00 00 00 40 3f 01 02 00 | 9f 00 + 51 zeros
IN  43 | 01 01 00 00 00 00 3f 01 02 00 | 00 ef + 51 zeros
```

To use CS 0 instead, keep report `0x43` and change `cs` and the expected
polarity bit: CS 0 is active-low, so flags become `37`.

A write-only exchange (`seq` 2, flags `1f`, TX only) sends one byte
`06`; the OK response repeats the count and carries no data. A read-only
exchange (`seq` 3, flags `2f`, RX only) carries exactly one fill byte,
`ff`, transmits it for each of the two clocked bytes, and returns
`12 34`; every byte after the fill byte is zero padding:

```text
OUT 43 | 02 01 00 00 00 40 1f 01 01 00 | 06 + 52 zeros
IN  43 | 02 01 00 00 00 00 1f 01 01 00 | + 53 zeros
OUT 43 | 03 01 00 00 00 40 2f 01 02 00 | ff + 52 zeros
IN  43 | 03 01 00 00 00 00 2f 01 02 00 | 12 34 + 51 zeros
```
