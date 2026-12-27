# OpenHIDBus host simulator

This standalone Python 3.10+ program models a small virtual OHBP v1 adapter.
It uses only the standard library and does not connect to USB or physical
peripherals. Start it from the repository root:

```sh
python3 host/simulator/server.py --port 0
```

The first stdout line is JSON containing the selected port, for example
`{"port":12345}`. Pass that port explicitly to a client. Stop the process
with Ctrl-C. The simulator is not included in the Python package or its
distribution; run it from a checkout. Connections are accepted only on
`127.0.0.1`. There is no authentication or encryption: use it only in a
trusted local environment, and do not send sensitive data.

Each TCP connection owns a separate fresh adapter and register memory. Changes
do not persist across connections, including separate CLI invocations.
Connections inactive for 300 seconds are closed. At most 16 connections can
be active; excess connections are closed. The server does not manage real
devices, sessions, HID handles, USB resets or other processes.

## Virtual devices

The adapter advertises one I²C channel and one SPI channel. Both start in
state 3, with their advertised startup clock at 100 kHz. A client must issue
the clock command and verify fresh INFO before transferring. Reports and
messages follow the [OHBP v1 reference](../../docs/reference/openhidbus-protocol.md);
this model is a limited test fixture, not a conformant-device certification.

* **I²C channel 0:** one seven-bit target at `0x50` and a 256-byte register
  array initialized to `00 01 ... ff`. A nonempty write sets the pointer from
  its first byte, then stores any remaining bytes, advancing and wrapping the
  pointer. Reads return bytes at the pointer and advance it with wraparound.
  Combined write/read is supported. Other valid addresses return
  `ADDRESS_NACK`. The exact supported clock is 100 kHz; transfer limits are
  32 bytes per direction. Address probes, ten-bit addresses and count-prefixed
  reads are not advertised.
* **SPI channel 0:** one active-low select, modes 0–3, and both bit orders.
  Full-duplex reads return the transmitted bytes, followed by the fill byte
  if necessary. Half-duplex reads return the fill byte. This deterministic
  echo is a virtual peripheral model, not an assertion about physical
  loopback. Clocks from 100 kHz to 1 MHz are modeled; larger ceilings select
  1 MHz. Limits are 32 bytes per direction and per exchange. Nondefault
  polarity, three-wire, disabled select and delays are not supported.

The model handles the basic clock, reset, transfer, exchange and fixed-default
SPI configuration paths needed for these examples. It does not model USB
descriptors, bus timing, arbitration, target delays, electrical behavior,
suspend/resume, hardware fault injection, or every OHBP conformance case.
It cannot establish real HID exclusivity or validate firmware behavior.

## Language-neutral report interface

This local TCP JSON Lines interface is **simulator IPC, not an OHBP wire
revision**. .NET, Rust and other clients can use ordinary TCP and JSON
libraries. All request and response lines are UTF-8 JSON objects terminated by
`\n`, one response per request, in request order. Keep a single connection
for one session. A line must be at most 1024 bytes including its newline;
oversized or unterminated lines close the connection.

| Request | Successful response | Meaning |
| --- | --- | --- |
| `{"op":"feature","id":1}` | `{"report":"<128 hex digits>"}` | Read a canonical 64-byte Feature report by numeric ID. Identity is `1`, System Reset status is `2`, and INFO IDs are `32` and `64`. Reset status is always Ready; System Reset writes are not supported. |
| `{"op":"write","report":"<128 hex digits>"}` | `{"ok":true}` | Submit one canonical 64-byte Output report, including report ID. |
| `{"op":"read"}` | `{"report":"<128 hex digits>"}` or `{"report":null}` | Take the next canonical Input report, or return immediately if none is queued. |

An invalid operation, field, Feature ID or report is answered with
`{"error":"<description>"}`. Clients must treat malformed or unexpected
responses, disconnects and timeouts as errors. A successful IPC `write` only
acknowledges processing of that IPC request; it does not prove that an OHBP
message was accepted or completed. The simulator can drop invalid frames,
and drops Output for a channel while its previous response is queued. Read and
validate the actual OHBP response. Each channel has one outstanding request;
responses from both channels share the `read` queue and must be demultiplexed.
Report framing, sequence numbers, correlation, validation and deadlines are
the client's responsibility. Do not retry an uncertain operation automatically.

The Python library supplies an opt-in client; see its
[simulator example](../python/README.md#local-simulator). No .NET or Rust host
library is included here.
