# OHBP open design questions

> Historical pre-v1 questions. These items do not describe unresolved choices
> in the released v1 contract; consult the v1 reference and its conformance
> status for the current design.

This page is informative. It tracks questions about the
[OpenHIDBus Protocol (OHBP) specification](reference/openhidbus-protocol.md)
that remain open.

Non-normative; changes need review and new vectors before adoption. The
interface identification scheme is decided in
[interface and endpoints](reference/openhidbus-protocol.md).

**Historical 0.1 freeze gate.** A failure here changes the
wire, so it cannot wait for a later minor.

| Gate | Required evidence before freeze |
| --- | --- |
| HID descriptor binding | Windows HID (`HidD_GetFeature`, `ReadFile`/`WriteFile`), Linux hidraw and macOS IOHIDManager expose all Feature, Output and Input reports through one handle by report ID with Report Counts above 63 |
| Multi-channel descriptor | The one-I²C/one-SPI template and a template with several channels per family behave as designed on all three OS families |
| Independent review | A second implementation authored without copying the first codec's expectations passes the same wire vectors and negative cases |
| USB and controller behavior | Firmware, USB captures, logic-analyser traces or another instrumented implementation confirm interrupt delivery, reset fencing and bus cleanup |
| Windows mixed-size HIDClass | Pass the [Windows HIDClass gate](../spec/openhidbus-conformance.md#windows-hidclass-gate) with 63-, 271- and 1023-byte channels |

The [report descriptor](reference/openhidbus-protocol.md)
declares every report under one top-level Application collection. The
encoding is specified, but the platform evidence above is not yet
available. If a platform fails, the fallback, such as one collection per
channel, is a wire change and requires new vectors and version review.

The remaining questions fall into two groups. Their status as freeze
blockers is determined by the normative freeze gates in the protocol.

**Needs evidence from real backends and controllers.** Answers may add
normative host or device rules, or a fallback path.

* Which host backends other than Linux hidraw deliver every Input report
  to multiple handles, and should a portable broker protocol share one
  adapter between processes?
* Which report sizes up to 1023, including reports larger than the
  endpoint packet, and interrupt OUT paths work across actual host
  backends (hidraw, hidapi's libusb backend, Windows and macOS)? Which
  backends pass short or long Output writes to the device unchanged
  rather than padding or rejecting them?
  Is a SET_REPORT fallback needed?
* Which host backends can cancel and join Output writes around a channel
  reset, and guarantee that a newly opened handle receives no older Input
  reports? Real USB devices are unverified.
* Which additional timing guarantees merit portable discovery fields?
* Which controllers can implement the shared-buffer approach without
  disrupting timing?

**Candidates for a later minor.** Each fits the
[layout extension policy](reference/openhidbus-protocol.md) through feature bits,
reserved `flags` bits or the reserved INFO bytes (I²C 24..39 and 48..62,
SPI 28..39 and 48..62, plus offset 15 in each), so none blocks 0.1.

* Deferred from 0.1 to keep the profile small, in proposed priority
  order for 0.2:
  1. A `discards` counter in the reserved INFO bytes. A request
     discarded while another is active, or for a wrong length, is
     otherwise invisible: the sender only sees a timeout.
  2. An explicit I²C bus clear (a reserved `reset` value and feature
     bit), so that a target holding SDA low no longer needs a power
     cycle.
  3. Monitored acquisition on a shared multi-master bus (`topology` 0 is
     reserved and such a bus is not exposed), a live SDA/SCL line-level
     sample, and byte and rejection counters.

  Which of these do real adapters need?
* One request per channel is outstanding at a time, which limits a
  channel to roughly one transaction per two polling intervals. An
  optional pipelining depth advertised in INFO, with responses in
  request order, would lift that ceiling at the cost of a longer ID
  history and a harder channel reset. Independent channels already run
  concurrently. Is there measured demand?

* A transaction must fit one report (51 I²C write and read bytes at the
  64-byte baseline, at most 1010 at `R_i` = 1023). Do adapters need a
  multi-report I²C mode?
* `std_clocks` guarantees only standard rates; other rates are learned by
  writing them. Is a maximum clock field needed for user interfaces?
* Should a future, separately advertised `I2C_SEQUENCE` command carry
  more than two segments, SMBus block reads or PEC? No command code is
  assigned.
* Should general call (address `0x00`) be a separately advertised I²C
  capability?
* A NACK of the final write byte returns DATA_NACK with that byte not
  counted, although it was transferred. Some targets NACK the last byte
  by design. Should a later minor report it distinctly?
* Which SPI options should a later minor add through the reserved
  `flags` bits 6..7, feature bits 1..3 and INFO bytes: holding the select
  across requests so that a target transaction can exceed one report,
  programmable select setup and hold or inter-byte delays, 3-wire
  half-duplex transfers, or a wider rate field? This profile always
  deasserts between requests.
