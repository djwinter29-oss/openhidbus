# OHBP open design questions

This page is informative. It tracks questions about the
[OpenHIDBus Protocol (OHBP) specification](../spec/openhidbus-protocol.md)
that remain open.

Non-normative; changes need review and new vectors before adoption. No
question blocks freezing 0.1: the interface identification scheme is
decided in [interface and endpoints](../spec/openhidbus-protocol.md#interface-and-endpoints). The
remaining questions fall into two groups.

**Needs evidence from real backends and controllers.** Answers may add
normative host or device rules, or a fallback path.

* Which host backends other than Linux hidraw deliver every Input report
  to multiple handles, and should a portable broker protocol share one
  adapter between processes?
* Which report sizes up to 1024 and interrupt OUT paths work across
  actual host backends, and which backends pass short or long Output
  writes to the device unchanged rather than padding or rejecting them?
  Is a SET_REPORT fallback needed?
* Which host backends can cancel and join Output writes around a channel
  reset, and guarantee that a newly opened handle receives no older Input
  reports? Real USB devices are unverified.
* Which additional timing guarantees merit portable discovery fields?
* Which controllers can implement the shared-buffer approach without
  disrupting timing?

**Candidates for a later minor.** Each fits the
[INFO extension policy](../spec/openhidbus-protocol.md#info-extension-policy) through feature bits,
reserved `flags` bits or the reserved INFO bytes (I²C 16..23 and 36..62,
SPI 36..62), so none blocks 0.1.

* Deferred from 0.1 to keep the profile small: an explicit I²C bus clear
  (a reserved `reset` value and feature bit), monitored acquisition on a
  shared multi-master bus (`topology` 0 is currently rejected), a live
  SDA/SCL line-level sample, and richer diagnostics such as byte,
  rejection and discard counters. Which of these do real adapters need?

* A transaction must fit one report of one packet (54 I²C write and read
  bytes at the 64-byte baseline, at most 1014 at `R` = 1024). Do
  adapters need a multi-report I²C mode?
* `std_clocks` guarantees only standard rates; other rates are learned by
  writing them. Is a maximum clock field needed for user interfaces?
* Should a future, separately advertised `I2C_SEQUENCE` command carry
  more than two segments, SMBus block reads or PEC? No command code is
  assigned.
* Should general call (address `0x00`) be a separately advertised I²C
  capability?
* Which SPI options should a later minor add through the reserved
  `flags` bits 6..7, feature bits 1..3 and INFO bytes: holding the select
  across requests so that a target transaction can exceed one report,
  programmable select setup and hold or inter-byte delays, 3-wire
  half-duplex transfers, or a wider rate field? This profile always
  deasserts between requests.
