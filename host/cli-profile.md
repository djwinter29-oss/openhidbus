# Proposed shared CLI profile

## Host command-line tools

The [Python CLI](python/README.md) implements a bounded set of I²C
and SPI commands and read-only `device list` and `device info` on Linux, plus a confirmed
`device reset`. The
[.NET CLI](dotnet/README.md) provides read-only discovery, Linux device
information, an operator-confirmed `device reset`, an experimental I²C scan
and bounded I²C and SPI commands. `--version` reports the CLI build's
informational version. Full profile verification remains incomplete.

The CLIs do not verify earlier session history or coordinate other processes.
Operators must ensure exclusive access and reset safety across invocations.
The CLI issues no OS-level USB reset; adapter recovery uses the
firmware System Reset (`ohbp device reset`), which re-enumerates USB. SPI requires a board-wide polarity mask and an
explicit no-external-selects declaration; verify both before use. Python is
the reference frontend; future frontends must match shared syntax, output,
exit behavior and safety rules, though platform-specific diagnostics may vary.

### Shared command syntax

The proposed Python, .NET and Rust front ends use the same `ohbp` command
names and supported syntax below. All three implement subsets; the Rust
frontend currently supports only read-only device listing and information.
Full conformance to this shared profile remains proposed.
The syntax follows the supported parts of
[`i2cget`](https://manpages.debian.org/trixie/i2c-tools/i2cget.8.en.html),
[`i2cset`](https://manpages.debian.org/trixie/i2c-tools/i2cset.8.en.html),
[`i2ctransfer`](https://manpages.debian.org/trixie/i2c-tools/i2ctransfer.8.en.html)
and
[`i2cdetect`](https://manpages.debian.org/trixie/i2c-tools/i2cdetect.8.en.html)
from i2c-tools 4.4, and the Linux
[`spidev_test` utility](https://github.com/torvalds/linux/blob/v6.12/tools/spi/spidev_test.c).
These are references for a bounded profile, not a claim of drop-in
compatibility. Brackets below mean optional arguments; `...` means one or more
repeated values.

```text
ohbp device info [--device PATH]
ohbp device list
ohbp device reset [--device PATH] [--timeout SECONDS] [-y]

ohbp i2cget [I2C-OPTIONS]
            I2CBUS CHIP [DATA [MODE [LENGTH]]]
ohbp i2cset [I2C-OPTIONS]
            I2CBUS CHIP DATA [VALUE ...] [MODE]
ohbp i2ctransfer [I2C-OPTIONS]
                 I2CBUS DESC [DATA ...] [DESC]
ohbp i2cdetect [I2C-OPTIONS] [--probe-mode write|read]
               [--start-address ADDRESS] [--end-address ADDRESS] I2CBUS

ohbp spidev_test [SPI-OPTIONS] [-y] --channel CHANNEL --cs SELECT
                  [-s HZ] -p PAYLOAD
```

`I2C-OPTIONS` stands for `COMMON-OPTIONS [-y] [--i2c-rate-hz HZ]`.
`SPI-OPTIONS` stands for `COMMON-OPTIONS [-D PATH]`
`[--spi-cs-polarity-mask MASK] [--mode MODE | [-H] [-O]]`
`[-L] [-C] [-b BITS] [-d US] [-w US] [-v]`. `COMMON-OPTIONS` is:

```text
[--device PATH] [--config FILE] [--confirm-board]
[--no-external-selects CHANNEL]...
```

Python implements these configuration options. Put options before
positional operands, after the subcommand; `-h` displays help and
`ohbp --version` the frontend version, both without bus access. See the [Python README](python/README.md) for current flags.

| Syntax | Shared profile |
| --- | --- |
| I²C selector and confirmation | `I2CBUS` is an OHBP I²C channel number, not a Linux bus number or name. I²C and SPI bus commands request confirmation unless `-y` is supplied. |
| `i2cget` | With no `DATA`, read one byte. With `DATA`, modes `b`, `w` and `i` read a byte, word or fixed-length I²C block; `b` is the default. `LENGTH` applies only to `i`, defaults to 32 and is limited to 1–32 bytes. |
| `i2cset` | `DATA` without values writes one byte (`c`). With values, `b` is the default; `b` and `w` take one value, and `i` takes 1–32 bytes. Words use SMBus little-endian order. |
| `i2ctransfer` | A descriptor is `rLENGTH[@CHIP]` or `wLENGTH[@CHIP]`, with a positive decimal length. The first descriptor supplies `CHIP`; a following descriptor may reuse it. Supply exactly `LENGTH` explicit bytes after a write descriptor. Support one read, one write, or one write followed by one read to the same address; the pair is one combined transaction. |
| `i2cdetect` | Scan `0x08`–`0x77` by default, using write-direction probes. The OpenHIDBus range and probe-mode options select a narrower range or read-direction probes; they do not enable reserved addresses or substitute a different probe. |
| `spidev_test` | `--channel`, `--cs` and payload are required. Speed is an optional ceiling in Hz. `-p` accepts literal text and `\xHH` byte escapes. Mode defaults to 0; `-H` sets CPHA and `-O` sets CPOL. `--mode` cannot be combined with either. `-L` requests least-significant-bit first; `-C` expects an active-high select and must agree with the board mask. Only 8-bit words and zero explicitly requested delays are supported; existing channel delays remain in effect. |

`CHIP` and scan bounds are seven-bit addresses in `0x08`–`0x77`.
`DATA` is an 8-bit register or short-write byte; numeric operands accept
decimal or `0x`-prefixed hexadecimal. Transfer lengths and SPI payloads must
also fit advertised channel limits. Unsupported modes, flags and message
sequences fail before bus activity rather than being approximated, split or
retried. In particular, Linux `-f`, `-a`, PEC, arbitrary I²C message lists,
SPI file I/O, automatic test patterns and nonzero SPI delays are outside this
profile. The upstream `i2cdetect` positional range and `-q` / `-r` switches
are not aliases for the OpenHIDBus scan options.

In the target, `--device PATH` selects the readable HID backend path shown by
`device list`; `-D PATH` is its SPI alias. A backend path is not necessarily a
Linux device node. Listing is read-only candidate discovery, not validation of
adapter identity. Display each path as a JSON string: escape quotes and
backslashes as required by JSON, and use JSON escapes for nonprinting or
terminal-control characters. Printable Unicode may be shown directly when the
output encoding supports it, or escaped otherwise. The quotes and escapes are
presentation, not part of the path.
`--device` takes the literal path, not its JSON representation. Quote it as
required by the user's shell; for example, the listed path `"adapter 1"` is
passed as `--device 'adapter 1'` in a POSIX shell. For paths containing control
characters, decode the JSON string and pass the resulting literal argument
using the shell's facilities or a subprocess API. For example, the displayed
JSON string `"bus\u001bport"` can be passed by Python without shell parsing:

```python
import subprocess

subprocess.run(["ohbp", "device", "info", "--device", "bus\u001bport"], check=True)
```

Support a path only when the frontend can represent it and pass it to the
backend without loss. If a candidate path cannot be represented, report the
limitation without printing unsafe bytes; `device list` exits with an error.
Such a candidate still counts when deciding whether selection is ambiguous.
Do not silently select a different candidate or open an unrepresentable path.
With exactly one candidate, a command may omit the path. With multiple
candidates, every command that opens an adapter must specify the path on that
invocation; a configuration file must not choose one implicitly. With no
candidates, a missing path when several exist, or an invalid or ambiguous
provided path, fail before opening an interface.
Revalidate the selected candidate before use. `device list` needs no path.
Paths may change or be reused and are not proof of adapter or board identity.

The Python CLI uses literal paths and JSON-safe presentation. A path is not
proof of identity; verify the intended adapter and board before bus access.

`--channel` and `--cs` select the SPI channel and select line. Scan direction
and bounds are explicit; read-direction probes can leave the bus stuck. Device
discovery remains read-only.

After an adapter reset, repeat discovery and establish that the returned
adapter is the intended one before any channel Output or applying saved
board settings. A matching path, session ID, protocol identity or a sole
candidate alone does not establish board continuity. Earlier `--confirm-board`
confirmation may carry across the reset only if board-specific evidence or
the operator's observation establishes that the same board remains connected;
otherwise obtain fresh explicit confirmation of the returned board and
settings, or stop if confirmation is unavailable. `-y` does not supply it.
Reassess safety after reset before affected SPI work. If the returned candidate
is ambiguous, stop rather than guess; rediscover and select explicitly without
automatically repeating the reset. This does not change the normal
one-candidate default before reset.

#### CLI configuration

The target accepts options, an explicitly named JSON file, or both; it does not
search for a default file. It requires `version: 1` and uses `device`,
`i2c[CHANNEL].rate_hz`,
`spi[CHANNEL].polarity_mask` and `spi[CHANNEL].external_selects`. Channel
keys are canonical decimal `0`–`15`. Saved I²C rates, SPI masks and
external-select declarations are board-specific settings and require a device
path. Rates and masks are integers; the only external-select declaration is
the string `"none"`. For example:

```json
{
  "version": 1,
  "device": "backend-path-1",
  "i2c": {"0": {"rate_hz": 100000}},
  "spi": {"0": {"polarity_mask": 0, "external_selects": "none"}}
}
```

This example assumes channel 0 exists in both families, its I²C devices
tolerate 100 kHz, and the SPI channel has only active-low selects and no
external selects. It is not evidence that any connected board meets those
conditions. JSON string escaping applies to `device`; its decoded value is the
literal backend path. For example, when the file is named `board.json`,
`ohbp i2cdetect --config board.json --confirm-board -y 0` uses the saved
settings only after the user checks the connected board. With multiple
candidates, that command also needs `--device PATH`.

A CLI rate overrides the file value; device paths and
SPI masks must agree. If the file supplies a path, it must match the selected
candidate but does not identify the connected board: it may have been reused.
Before applying saved board-specific settings, including before an
adapter-wide reset that depends on them, require `--confirm-board` on that
invocation. It explicitly declares that the user has checked that the
connected board and saved settings match. Neither a matching path nor `-y`
counts as confirmation; never persist or infer it. Confirmation is not
authentication or a substitute for assessing current external-select and reset
safety.

Reject invalid or duplicate keys, repeated scalar
options, unadvertised channels, and missing, conflicting or already-unverifiable
requirements before Output or reset. Bus work uses unverified history.
An omitted I²C rate or SPI ceiling uses the current validated INFO clock,
which may differ from the startup rate. Prepare it when required, including
state 3; do not send a clock command to a ready channel solely to establish
local history. The user must verify that the rate is safe for the attached
devices.
SPI also needs the board-wide mask and physical-safety assurance. The user
must ensure exclusive access. Unverified history carries the risk of stale
traffic and uncertain earlier work; it does not establish synchronization.
CLI documentation must explain that earlier traffic can be mistaken for the
current operation and that even a successful-looking result may be stale.
Bus commands and their help do not carry a routine history warning.

A reset requires explicit intent and safety assurance for every SPI channel,
including unopened channels. A `none` declaration covers only its channel;
otherwise a trusted owner or backend must provide assurance. A safe explicit
reset may establish a new session, but cannot by itself exclude old
host-buffered traffic. There is no implicit reset or retry.

Verified CLI history is deferred: no evidence source or backend check is
specified for the proposed CLI, so the CLI has no history option or
configuration key. Do not add one until a documented and tested provider can establish the
boundary described in [verifying history](../docs/reference/openhidbus-host.md#sharing-and-handover),
including exclusion of earlier requests and mistakable Input. A flag, file
value, exclusive access, matching session ID or USB reset alone is not that
evidence.

#### SPI payload bytes

The target interprets `-p` as Unicode text: encode literal characters as
UTF-8 without normalization, and replace each `\xHH` with the single byte
given by its two hexadecimal digits. Other backslashes are literal; an
incomplete or non-hexadecimal `\x` escape, an unencodable argument, or an
empty payload is a parser error before bus access. Escapes may represent any
byte, including `\x00` and bytes that are not valid UTF-8. For example, the
literal `A` followed by U+00E9 and `\xff` produces `41 c3 a9 ff`. Quote
payloads to prevent shell interpretation.

The Python CLI applies this UTF-8 rule; its tests cover literal Unicode,
arbitrary byte escapes and unencodable arguments.

#### Shared output and exit behavior

Frontends use the same output and exit behavior. Print requested read data to
stdout and diagnostics to stderr. If a validated error response contains
reliable data for an explicitly requested read, print only those bytes to
stdout as lowercase `0xNN` values separated by single spaces and followed by a
newline, for I²C and SPI alike. For example, one byte of an incomplete word
read is `0x12`, not a padded word. This also applies if all requested read
bytes arrived but the operation later failed. Identify the data as belonging
to a failed operation on stderr, explicitly saying when it is partial, and
return a failure exit code. If no read bytes are reliable, print no read data.
Report the peer status and reliable read and write counts on stderr; display
unknown write progress as `unknown`, not as a byte count. Do not invent data
for unknown completion or print unsolicited payloads.

Scan results distinguish accepted ACK, accepted NACK (`--`) and addresses
without an accepted result (`??`). Under unverified history
even an accepted ACK or NACK may be stale. On
an error or interruption, retain accepted results, mark addresses without an
accepted ACK or NACK `??`, including unattempted addresses, and report an
incomplete scan on stderr. An interrupted probe may have executed; do not
retry it automatically. These output guarantees apply while the output streams
remain writable. `device list` reports candidate paths; `device info` reports
adapter and channel information. Neither probes peripherals. `device reset`
requests one confirmed System Reset, waits a bounded time for the adapter to
return, and succeeds only when the returning adapter is confirmed; it never
repeats the reset. Python prints
reliable partial read data and preserves accepted scan cells on interruption.
Its session-level interruption handling is not yet complete.

The target exits 0 on success, 2 on parser errors, 130 on interruption and 1
on other failures.
Diagnostics distinguish peer errors, transport failures and unknown completion,
preserving known status and progress. Do not log addresses or payloads by
default; explicit read results and verbose SPI output are caller-requested.
See the [Python README](python/README.md) for current output.

For successful operations, these stdout examples are shared-profile targets;
each shown line ends in a newline. Warnings and clock diagnostics are separate
on stderr.

| Operation | Example stdout |
| --- | --- |
| I²C byte read | `0x12` |
| I²C word read of bytes `34 12` | `0x1234` |
| I²C block or `i2ctransfer` read of bytes `12 34` | `0x12 0x34` |
| I²C write without a read | empty |
| Non-verbose SPI exchange receiving bytes `12 34` | `1234` |

Verbose SPI prints `TX |` and `RX |` lines with uppercase, space-separated
bytes. A scan prints columns `0`–`f` and rows `00:`–`70:` with one cell per
address: lowercase two-digit address for accepted ACK, `--` for accepted NACK,
`??` for no accepted result and blanks outside the requested range. For
example, the populated part of a row may read `08 -- 0a ??`. Flush accepted
cells as they become available.

`device list` prints candidate paths as the JSON strings described above;
ordering is not identity. `device info` prints the selected path, firmware
version if reported, session, channel counts, and each channel's information
or an explicit unavailable indication. An unknown firmware version is
reported as unavailable; it does not establish capabilities or identity.
A successful `device reset` prints a completion line,
the returning path and its session. These examples and output shapes are test targets, not
evidence that all frontends implement them.

### Examples and discovery

In the target, a user with multiple candidates selects a path for each
adapter-opening command. Replace `backend-path-1` with a path from the list:

```sh
ohbp device list
ohbp device info --device 'backend-path-1'
ohbp i2cdetect --device 'backend-path-1' \
  --i2c-rate-hz 100000 -y --start-address 0x50 --end-address 0x57 0
```

These examples assume one candidate:

```sh
ohbp i2cdetect --i2c-rate-hz 100000 \
  -y --start-address 0x50 --end-address 0x57 0
ohbp spidev_test -y --channel 0 --cs 0 \
  --spi-cs-polarity-mask 0x00 --no-external-selects 0 \
  --mode 0 -s 1000000 -p '\x9f\x00'
```

The SPI example assumes a board verified to have only active-low selects and
no external selects on channel 0.
Scan only buses whose peripherals tolerate the chosen probe. Only ADDRESS_NACK
means no response; other errors stop the scan.
