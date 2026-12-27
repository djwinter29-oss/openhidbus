# Host command-line tools

**Status: initial Python frontend and HIDAPI discovery are implemented.** The
[Python project](../host/python/README.md) provides top-level
`i2cget`/`i2cset`/`i2ctransfer` commands and a `spidev_test`-style subset.
The CLI uses built-in HIDAPI selection, not an external provider factory.
However, the current backend refuses all bus requests before writing because
it cannot establish exclusive interface ownership or exclude stale traffic.
Other commands and full Linux-tool compatibility remain proposals.

## Boundary

The CLI MUST call the corresponding host library for discovery, capability
checks, transactions, response validation and errors. It MUST NOT duplicate
the OHBP codec, HID framing, retry policy or bus transaction implementation.
The first reference CLI will be Python and MUST use the Python host library.
The current Python syntax and output are documented in the
[Python README](../host/python/README.md). Discovery commands and any broader
cross-language interface remain proposed. If language-specific front ends are
later added, command names, arguments, output, exit behavior and safety rules
MUST match.

## Proposed command families

Examples are illustrative; exact option names and output formats remain
open.

| Purpose | Example |
| --- | --- |
| List discovered OHBP channels (no peripheral bus probing) | `ohbp device list` |
| Inspect one selected channel and its capabilities | `ohbp device info --device <selector>` |
| Read a register from an explicit I²C target | `ohbp i2cget --device path:<hex> -y 0 0x50 0x10` |
| Write a register on an explicit I²C target | `ohbp i2cset --device path:<hex> -y 0 0x50 0x10 0xab` |
| Perform one atomic I²C write-read | `ohbp i2ctransfer --device path:<hex> -y 0 w1@0x50 0x10 r2` |
| Perform one SPI full-duplex exchange | `ohbp spidev_test -D path:<hex> --channel 0 --cs 0 -s 1000000 -p '\x9f\x00'` |

The Python commands do not accept `--backend`. `--device` or `-D` selects a
HID path using `path:<hex>`; it may be omitted only when exactly one OHBP
interface is found. The positional `I2CBUS` value is the OHBP channel number,
not a Linux `/dev/i2c-*` bus. Linux-specific flags and device-node semantics
are not implied. The command syntax documents the intended interface, but
actual bus operations currently fail closed as described above.

Display the adapter selector, report ID, bus type and channel ID for each
entry. Display the I²C and SPI channel counts from the Device Identity report.
`device info` also shows firmware as major.minor.patch (or unavailable),
the separate wire version, limits and applicable select polarities. For
I²C it shows the committed `clock_hz`, supported features, topology,
clock-stretch limit and channel state. For SPI it shows the committed
`clock_hz`, `min_hz` and `max_hz`, supported modes and bit orders, committed
settings and channel state. `--max-speed` sets the SPI ceiling in Hz; display
the committed rate.

Do not reset a shared adapter implicitly to recover a failed command. A channel
reset on either family needs exclusive ownership of that channel and explicit
user intent, for example a `--reset` option. After the reset returns `OK`, the
host library reads INFO and
[checks it](reference/openhidbus-protocol.md#channel-states) before the next
request. A channel reset cannot recover a
[transport failure](reference/openhidbus-protocol.md#transport-failures), which
needs a new USB session. Report a channel that stays inhibited after one further
reset; do not loop.

Every bus operation MUST identify its adapter, channel and target explicitly or
through an unambiguous user configuration. Validate advertised settings and
transfer limits before submission. Never silently split a bus transaction,
round a requested speed up, or retry an operation with uncertain completion.
Display received data unambiguously and distinguish device errors from
transport failures and unknown completion.

## Safe discovery

`device list` and `device info` read the Device Identity report and channel discovery;
multiple listed channels may share an adapter. They MUST NOT
scan I²C addresses or issue speculative bus probes. In particular,
do not reproduce `i2cdetect`-style address probing by default: some targets
interpret probes as real commands or enter an unexpected state. Any future
diagnostic that actively accesses bus targets requires explicit opt-in,
clear warnings and device-specific safety guidance.

## Implementation and tests

The Python package implements the command parsers and library facades. Its
HIDAPI backend currently performs read-only selection/discovery and refuses
all bus requests before Output. Tests cover command parsing, fake-library
behavior, protocol codecs and that fail-closed guard; they do not prove OS
ownership, HIDAPI deadlines, hardware behavior or full v1 conformance.
Hardware checks remain separate and opt-in. If other language front ends are
later added, run the same CLI contract tests against them.
