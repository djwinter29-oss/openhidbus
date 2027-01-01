# Language API profiles

These are target profiles for thin bindings, not claims of drop-in
compatibility or implementation evidence. The
[implementation status](implementation-status.md) records current behavior.
Each binding exposes a bounded subset of its established I²C/SPI API and
rejects unsupported operations rather than approximating bus semantics.

## Shared boundary

- Map each call to one supported I²C transaction, SPI exchange or channel
  setting operation. Reject unsupported shapes before Output; never split or
  automatically retry a potentially executed operation.
- Provide separate adapter control for discovery, adapter status and explicit
  System Reset. Status uses reports `0x01` and `0x02`, not channel INFO.
- Expose per-channel settings not covered by compatibility APIs:
  `I2cChannel.set_clock(rate_hz)`, `SpiChannel.set_clock(ceiling_hz)` and
  `SpiChannel.set_config(settings)`. Use idiomatic equivalents in other
  languages.
- Configuration changes only that channel, is serialized with its operations
  and does not reserve settings for a later call.
- When a transfer depends on a particular clock or SPI configuration, provide
  expected values with the transfer so validation and the dependent operation
  share one channel gate. Bindings that combine setting commands with a
  transfer must keep those commands and their INFO checks under the same gate.
  A standalone setter followed by another call is not
  a composite atomic operation; callers must coordinate that sequence.
- Native channel handles may expose an explicit caller-requested Channel
  Reset; never invoke it automatically, and do not add reset methods to
  compatibility facades.
- Native SPI handles may expose caller-supplied external-select coordination
  where the binding supports that mode. Compatibility facades remain
  automatic-select only; bindings without coordination reject that mode.
- Follow the [host architecture](../docs/design/host-architecture.md) and
  [host reference](../docs/reference/openhidbus-host.md) for channel context,
  INFO timing, response attribution, errors, reset and safe reuse. Do not add
  history, diagnostics or automatic recovery APIs.

## Adapter control

Keep adapter control separate from the I²C/SPI APIs. `discover(device_path=None)`
selects an exact backend path or, without one, requires exactly one candidate.
The path is a selector, not authentication. Discovery validates Device
Identity (`0x01`) and status (`0x02`), which must be `Ready` or `Rebooting`.

`status()` reads only those reports. It does not read channel INFO, infer
channel readiness or probe the bus. `reset()` makes one explicit Reboot
request; acceptance is not confirmation, and an uncertain write is not
repeated. The caller must establish exclusive ownership and board/external-
select safety. Reset coordination, confirmation and new-handle requirements
are defined in the [host architecture](../docs/design/host-architecture.md#errors-and-recovery).

## Python

The Python binding uses the `openhidbus` import name and mirrors bounded
portions of [`smbus2`](https://smbus2.readthedocs.io/en/latest/api.html) and
[`spidev`](https://github.com/doceme/py-spidev/blob/v3.8/README.md); this is
not a drop-in compatibility promise. Import adapter acquisition, supported models
and interface types from `openhidbus.ohbp`. Python consumers use public adapter
operations, not native channel engines. Configure explicitly with
`Adapter.i2c_set_clock`, `Adapter.spi_set_clock` and `Adapter.spi_set_config`,
separate from `SMBus` and `SpiDev`.

Python transactions do not configure channels implicitly. Configure clocks and
SPI settings through the adapter handle first. Each transaction reads fresh
INFO under the channel gate and requires Ready, while transport correlation
and uncertainty checks remain mandatory. An I²C `rate_hz` is an expected exact
current rate. SPI `max_speed_hz` and per-transfer speeds constrain the current
clock without selecting a new rate; use the explicit clock setter to select
the highest realizable rate under a ceiling. Supplied SPI settings must match
current INFO. Reject mismatches before bus activity instead of reconfiguring.
Separate setters do not reserve values for a future transfer.

The Python adapter factory reuses one live object per hardware selector within
the process. Wrappers borrow that object; closing a wrapper does not close the
adapter. Explicit adapter close affects all borrowers, and later acquisition
reopens it. Reuse does not establish connectivity or coordinate other processes.

<a id="python-smbus2"></a>

### I²C: `smbus2`

Support byte, word and fixed-length block reads/writes; capability-gated
`write_quick` and count-prefixed `read_block_data`; and `i2c_rdwr` with one
read, one write, or one write followed by one read to the same address.
Combined write-read remains one bus transaction. Word data is little-endian.

Preserve the API's seven-bit address behavior and reject unsupported address
modes, empty phases, arbitrary message lists, PEC and unsupported SMBus
operations before bus activity. Enforce the upstream block-size limit at the
facade boundary. Report protocol and transport failures as `OSError` values;
do not add `read_quick` or a custom exception carrying protocol diagnostics.

`SMBus(bus)` selects the corresponding channel on the uniquely selected
adapter. If adapter selection is ambiguous, fail before Output. There is no
OpenHIDBus-specific `adapter=` argument. For explicit adapter-path selection,
use the adapter-handle selection mechanism and pass the chosen channel to the
compatibility facade. An `i2c_msg` has no OS buffer pointer, and `fd` is
unavailable because this is not a Linux device node.

<a id="python-spidev"></a>

### SPI: `spidev`

Support advertised modes and bit order, eight-bit words, one exchange for
`xfer`, `xfer2`, `xfer3`, `readbytes` and `writebytes`, and per-transfer speed
within the configured ceiling. Preserve the upstream return behavior for list,
tuple and new-result arguments where practical.

Reject unsupported widths, oversized transfers and multi-segment or
held-select semantics rather than splitting an operation. Map standard SPI
settings such as `cs_high` directly when the channel supports them. Keep this
compatibility facade automatic-select only; a native SPI channel may expose
external-select coordination. Do not add `adapter=` or a board-wide
polarity-mask option. There is no OS file descriptor, so `fileno()` is
unsupported.

## .NET: `System.Device`

Expose bounded `System.Device.I2c.I2cDevice` and
`System.Device.Spi.SpiDevice` subsets. A platform provider may be needed to
open an OpenHIDBus-backed device; it is construction glue, not an extension to
the I²C/SPI operation surface. Expose the per-channel clock and SPI
configuration controls through the provider's channel handle, with the same
scope and serialization rules as the Python channel API.

`WriteRead` is one combined I²C transaction. SPI read, write and full-duplex
transfer each use one exchange and one select interval. Accept supported
addresses, modes, clocks and widths; fail unsupported settings or transfer
shapes before Output. Use ordinary .NET exceptions for errors; keep
OpenHIDBus-specific adapter reset and discovery operations in AdapterControl.
Keep caller-directed channel reset and any external-select safety owner on
native channel handles, not the `System.Device` facades. Do not add diagnostic
result properties or automatic recovery APIs.

<a id="spi-api"></a>

## Rust: `embedded-hal`

The target is a bounded adapter to the established
[`embedded-hal` I²C](https://docs.rs/embedded-hal/1.0.0/embedded_hal/i2c/trait.I2c.html)
and [SPI](https://docs.rs/embedded-hal/1.0.0/embedded_hal/spi/trait.SpiDevice.html)
traits, not a second OpenHIDBus-native operation API.

Preserve each trait operation's transaction and select boundaries. Reject
unsupported I²C transaction sequences and SPI multi-operation transactions
before bus activity rather than splitting or combining them. Adapter-handle
construction may be platform-specific. A channel handle may additionally
expose the same clock, SPI-configuration and caller-directed channel-reset
controls. This profile does not add OpenHIDBus history, diagnostics, automatic
recovery or external-select coordination; reject external-select operation
before Output.
