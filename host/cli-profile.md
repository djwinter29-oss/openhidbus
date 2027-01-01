# Host command-line profile

This target profile describes a thin CLI over the host library, not a second
protocol implementation or recovery supervisor. Current behavior is recorded
in the host implementation-status documents.

`device info` uses the AdapterControl module and reports only validated Device
Identity report `0x01` and the read status from report `0x02`. It does not read
per-channel INFO or probe a bus.

`device reset` warns that reboot interrupts all channels and prompts unless
`-y` is supplied. It makes one reset request, reports acceptance separately
from confirmation and never repeats an uncertain write. `-y` skips only the
prompt. The caller must meet the ownership and board-safety requirements in
the [host architecture](../docs/design/host-architecture.md#errors-and-recovery).

## Scope

- Preserve one command's I²C transaction or SPI exchange boundary.
- Expose only operations supported by the corresponding host API profile.
- Reject unsupported command sequences before bus activity.
- Return the library's result or error; never retry a potentially executed
  operation automatically.
- Permit adapter-path and channel selection needed to open the device.

The CLI does not expose Channel Reset, automatic recovery, cross-process
handover, failure-time INFO diagnostics, unverified-sequence options,
board-safety assertion workflows or external-select coordination.
`device reset` is a separate explicit action, not an automatic recovery
response.

## Command shape

```text
ohbp [--device PATH] device list
ohbp [--device PATH] device info
ohbp [--device PATH] device reset [-y]
ohbp [--device PATH] i2cget [OPTIONS] I2CBUS CHIP [DATA [MODE [LENGTH]]]
ohbp [--device PATH] i2cset [OPTIONS] I2CBUS CHIP DATA [VALUE ...] [MODE]
ohbp [--device PATH] i2ctransfer [OPTIONS] I2CBUS DESC [DATA ...] [DESC]
ohbp [--device PATH] i2cdetect [OPTIONS] I2CBUS
ohbp [--device PATH] spidev_test [OPTIONS] --channel CHANNEL --cs SELECT -p PAYLOAD
```

The I²C commands follow the bounded `i2c-tools` profile; the SPI command
follows the bounded `spidev_test` profile. They are not drop-in replacements:
reject unsupported operands rather than splitting or approximating operations.
See the [API profiles](api-profiles.md) for supported semantics.

`--device PATH` is a global option before the subcommand and selects an exact
backend path. Without it, commands that open an adapter require exactly one
candidate; `device list` may enumerate candidates. The path is a selector, not
authentication. `I2CBUS`, `CHANNEL` and `SELECT` identify their corresponding
channel or peripheral selection.

`-h` and `--version` perform no bus access.
