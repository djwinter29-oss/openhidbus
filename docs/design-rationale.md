# OHBP design rationale

This page is informative. It explains why the
[OpenHIDBus Protocol (OHBP) specification](../spec/openhidbus-protocol.md)
makes some of its choices. It adds no requirements; if it appears to
conflict with the specification, the specification wins.

## Reserved seven-bit addresses

The I²C specification reserves `0x00..0x07` and `0x78..0x7f` for general
call and START byte, CBUS, other bus formats, High-speed master codes,
the ten-bit prefix and Device ID. Sending them as an ordinary transfer
would broadcast, switch bus mode or address every target. A later
capability may add general call explicitly.

## SPI clock ceiling

Unlike I²C, where every accepted rate is exact, SPI controllers derive
SCK by division, so the device reports the resulting rate instead of
rejecting every inexact request.

## SPI direction bits

Write-only exchanges suit displays, DACs and flash programming, and need
no receive buffer; read-only exchanges suit targets that stream data
without a command, such as some ADCs, and spare the host from building
dummy bytes. A command followed by a reply needs full duplex, because
both must share one select interval. The bits save device buffering and
host copying, not USB bandwidth: every request and response is still one
report of `R` bytes.

## Diagnostic counter width

0.1 keeps three 32-bit counters (`transactions`, `faults`, `resets`) so
that most of the INFO tail stays free for later minors. Request counters
wrap slowly because the interrupt OUT endpoint limits how many reports
can arrive, so periodic reading suffices. Byte, rejection and discard
counters were left out to keep firmware small.
Every counter except `resets` is best-effort, so that no fault handler,
reset or race between contexts ever has to do extra work, or take a
lock, only to keep a statistic exact. `resets` stays exact because it is
updated together with `reset_epoch`, which hosts already rely on.

## Discarding busy-time requests

A report arriving while the channel is busy means the host broke the
one-outstanding-request rule or a second client shares the channel.
Answering it would create a second kind of Input report that hosts must
order against the primary response. Discarding it keeps one Input report
per accepted request; the active request is unaffected, and the
sender sees a timeout.

## Interface identification

HID reserves `0xFF00..0xFFFF` for vendor pages and no registry assigns
them, so no registration can make these values unique. OHBP therefore
identifies an interface in three layers: the usage values, the complete
descriptor fingerprint and the `signature` in the Device Identity
report, which a host reads only after the first two match, or on an
explicitly selected interface whose descriptor evidence is incomplete,
as the [identity-only
candidate](../spec/openhidbus-host.md#identifying-an-ohbp-interface)
allows. A foreign device would have to match all three by accident; a
deliberate imitation is covered by [security
considerations](../spec/openhidbus-protocol.md#security-considerations).
Adapters are told apart by the USB path, VID/PID and strings, and
optionally `device_uid`, which privacy-sensitive products may report as
zero.

## One report per transaction

One size and one packet per report remove multi-packet reassembly,
short-packet recovery and asymmetric limits from every implementation. A
transaction therefore never spans reports: at most 54 bytes in each I²C
direction and 56 SPI bytes at the baseline, and 1014 and 1016 at `R` =
1024; see [I²C payload
sizing](../spec/openhidbus-protocol.md#i²c-payload-sizing) and [SPI
payload sizing](../spec/openhidbus-protocol.md#spi-payload-sizing).
Neither devices nor host libraries split a transaction. An application
may issue a larger target operation as several transactions only where
the target accepts a STOP or a deselect between them, for example one
flash page per exchange.

## I²C execution budget example

A seven-bit write-read at 100 kHz with 258 write and 256 read bytes
needs `9 * (258 + 256 + 2) + 3` = 4647 clocks, or 46.47 ms, before
stretching, scheduling and cleanup. Budget for the committed clock under
concurrent load.