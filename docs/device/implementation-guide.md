# OHBP device implementation guide

> Pre-v1 implementation notes. Review every wire-related detail against the
> released protocol before applying it to an OHBP v1 adapter.

This guide is informative. It collects implementation techniques for
adapters; it adds no requirement and does not override the
[OpenHIDBus Protocol (OHBP) specification](../reference/openhidbus-protocol.md)
or the [device implementation reference](../reference/openhidbus-device.md).

## Shared I²C payload buffer

Each independent channel can reuse one `max(max_write, max_read)` byte
buffer for both phases (54 bytes at the baseline report size). Keep the
request fields and progress counters separate from the payload.

1. Start each transfer with zero valid receive bytes. A write-only
   transfer returns no data, not a buffer of zeros or an echo of the write
   data.
2. Before a read, clear the entire receive area (`max_read` bytes) to
   zero. For write-read, wait until the write succeeds and the controller
   and DMA have released the write data, then clear before reception
   starts, without inserting a STOP. This requires a controller and driver
   that permit the work between phases without violating bus timing or
   stretching beyond an applicable limit. Use separate storage if they
   cannot.
3. Fill the buffer from offset zero with actual bus data. Only a
   successful read of all `r` bytes makes them available as response data.
   Never use initialization zeros to complete a short read. Retain the
   result until the transport no longer needs it.

Use one write-read for a register read rather than separate transfers.
Measure buffer clearing and repeated-START timing on controllers that
share storage; these are measurement targets, not performance claims.
