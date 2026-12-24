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
SCK by division, so the host writes a ceiling and the device reports the
rate it committed instead of rejecting every inexact request. The rate is
a 32-bit Hz field so the protocol imposes no practical SCK limit or
granularity; only the adapter's `min_hz` and `max_hz` bound it. Folding
the budget into `min_hz` leaves a single rejection rule for ceilings.

## Select polarity mismatch

A request whose `flags` bit 3 differs from the advertised `cs_high` bit
returns UNSUPPORTED rather than INVALID. The bit states the polarity the
host expects; a mismatch means the adapter cannot provide what the host
asked for on that select, the same class of failure as an unadvertised
mode, rather than a malformed or out-of-range value.

## SPI direction bits

Write-only exchanges suit displays, DACs and flash programming, and need
no receive buffer; read-only exchanges suit targets that stream data
without a command, such as some ADCs, and spare the host from building
dummy bytes. A command followed by a reply needs full duplex, because
both must share one select interval. The bits save device buffering and
host copying, not USB bandwidth: every request and response is still one
report of per-channel `R_i` bytes.

## Diagnostic counter width

0.1 keeps two 32-bit counters (`transactions`, `faults`) so
that most of the INFO tail stays free for later minors. Request counters
wrap slowly because the interrupt OUT endpoint limits how many reports
can arrive, so periodic reading suffices. Byte, rejection and discard
counters were left out to keep firmware small.
Both counters are best-effort, so that no fault handler,
reset or race between contexts ever has to do extra work, or take a
lock, only to keep a statistic exact. A separate diagnostic reset counter
was dropped: the 32-bit `reset_epoch` already counts completed resets for
the current USB session and is part of transaction correlation.

## One clock field

Both families carry the clock as `clock_hz`, a `u32` in Hz at INFO
offset 16, and write it at the same offset. I²C commits it exactly and
SPI treats it as a ceiling, but one unit, width and offset leave hosts
and firmware one encoding and one 64-bit budget formula. Earlier drafts
used a 16-bit kHz field for I²C, which could not express rates such as
the 3.4 MHz High-speed mode a later profile may add.

## Clock-stretch tolerance

A stretch timer counts in whole milliseconds, starts at an arbitrary
phase of its tick and may run from a clock with a few percent error.
The window between `stretch_ms` and `stretch_ms + 1 + stretch_ms / 8`
covers one tick of phase plus 12.5 % of rate error, which suits common
millisecond tickers and RC oscillators, while keeping the abort bound
simple integer arithmetic. Targets may rely only on `stretch_ms`.

## Epoch-bound transaction IDs

Earlier drafts correlated responses with a free-running 16-bit host
sequence that continued across resets and started each session at an
unpredictable value. Its protection was probabilistic: a new owner could
still pick an ID that a previous owner's late report carried, and a
reset by another client was invisible until something timed out.

Every path that can leave a response in flight already ends in a channel
reset, and every reset changes `reset_epoch`. Binding the epoch into the
`id` (`seq` at offset 0, little-endian 32-bit `epoch` at offsets 1..4)
turns that into a
deterministic rule: a pre-reset report can never match a post-reset
request, and a request carrying an epoch the device no longer holds is
rejected with STALE_EPOCH before any bus effect, which exposes a foreign
reset at once.

The cost is an 8-bit `seq` within an epoch. That is enough: a channel
has one outstanding request, so `seq` only has to differ from its
predecessor, which DUPLICATE checks. The epoch has 2^32 distinct values
and does not wrap: at `0xffffffff`, reset requires a new USB session or
adapter power cycle. Residual exposures are reports buffered across a
USB reset (where the epoch restarts at 0 and backend evidence is still
required) and two clients in one epoch, which single ownership already
forbids.

## Discarding busy-time requests

A report arriving while the channel is busy means the host broke the
one-outstanding-request rule or a second client shares the channel.
Answering it would create a second kind of Input report that hosts must
order against the primary response. Discarding it keeps one Input report
per accepted request; the active request is unaffected, and the
sender sees a timeout.

## Interface identification

The values spell the protocol: page `0xFF4F` ends in ASCII `O` and
usage `0x4842` is `HB`. HID reserves `0xFF00..0xFFFF` for vendor pages
and no registry assigns them, so no registration can make these values unique. OHBP therefore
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

One report size and one report per transaction remove OHBP-level
fragmentation, reassembly and asymmetric limits: one OHBP request is one
complete bus transaction. Packetization stays below OHBP. A report
larger than the endpoint packet is one USB transfer that the USB stack
splits and the device receives whole before acting. For example, a
260-byte SPI exchange is a 271-byte Output report (ID, 10 fixed bytes,
260 data bytes), which full speed carries in five packets of up to 64
bytes. The 64-byte baseline stays one packet for the widest host
support. A transaction never spans
reports: at most 51 bytes in each I²C direction and 53 SPI bytes at the
baseline, and 1010 and 1012 at `R_i` = 1023; see [I²C payload
sizing](../spec/openhidbus-protocol.md#i²c-payload-sizing) and [SPI
payload sizing](../spec/openhidbus-protocol.md#spi-payload-sizing).
Neither devices nor host libraries split a transaction. An application
may issue a larger target operation as several transactions only where
the target accepts a STOP or a deselect between them, for example one
flash page per exchange.

## No multiples of 64 on mixed-size adapters

A report whose length is a multiple of the packet size ends in a full
packet, so the receiver cannot tell that it has ended unless the sender
adds a zero-length packet. Stacks differ in whether they do. The Linux
`usbhid` driver, for example, sizes its interrupt IN read for the longest
Input report and does not ask for a zero-length packet after Output.
Rather than depend on that, OHBP avoids the case: once any report needs
more than one packet, every report must end in a short one.

The cost is one byte: a 64-byte channel becomes 63 bytes beside a larger
one, and the maximum becomes 1023. In return, the device always knows
where the next report starts, can ignore zero bytes that a host API
appends, and needs no timer or endpoint shutdown.

An abandoned Output still needs both a reset and a flush. Take an adapter
with 63-, 271- and 1023-byte channels. Suppose 256 bytes of a 271-byte
EEPROM write arrive and the host then sends a small 63-byte request. Its
first 15 bytes complete the old report, and its other bytes are zero,
which is allowed after a report. The device would
write a corrupted page. The reset prevents execution; the flush supplies
the end, so that no real request is lost.

## I²C execution budget example

A seven-bit write-read at 100 kHz (`clock_hz` 100,000) with 258 write
and 256 read bytes needs `9 * (258 + 256 + 2) + 3` = 4647 clocks, or
46.47 ms, before
stretching, scheduling and cleanup. Budget for the committed clock under
concurrent load.