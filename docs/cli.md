# Host command-line tools

**Status: initial Python frontend and direct Linux HIDAPI access are implemented.** The
[Python project](../host/python/README.md) provides top-level
`i2cget`/`i2cset`/`i2ctransfer` commands, a `spidev_test`-style subset, and
read-only `device info`.
The CLI uses built-in HIDAPI selection, not an external provider factory.
Linux physical bus operations require the explicit `--reset-usb-on-start`
policy. Each bus-command invocation resets the adapter and begins a fresh
session. The host serializes requests within its opened session, but does not
reserve the adapter or coordinate other processes; callers must manage any
shared hardware access. Other commands and full Linux-tool compatibility
remain proposals.

## Boundary

The CLI MUST call the corresponding host library for discovery, capability
checks, transactions, response validation and errors. It MUST NOT duplicate
the OHBP codec, HID framing, retry policy or bus transaction implementation.
The first reference CLI will be Python and MUST use the Python host library.
The current Python syntax and output are documented in the
[Python README](../host/python/README.md). `device list` and any broader
cross-language interface remain proposed. If language-specific front ends are
later added, command names, arguments, output, exit behavior and safety rules
MUST match.

## Proposed command families

Examples are illustrative; exact option names and output formats remain
open.

| Purpose | Example |
| --- | --- |
| List discovered OHBP channels (no peripheral bus probing) | `ohbp device list` |
| Read a register from an explicit I²C target | `ohbp i2cget --reset-usb-on-start --device path:<hex> -y 0 0x50 0x10` |
| Write a register on an explicit I²C target | `ohbp i2cset --reset-usb-on-start --device path:<hex> -y 0 0x50 0x10 0xab` |
| Perform one atomic I²C write-read | `ohbp i2ctransfer --reset-usb-on-start --device path:<hex> -y 0 w1@0x50 0x10 r2` |
| Perform one SPI full-duplex exchange | `ohbp spidev_test --reset-usb-on-start -D path:<hex> --channel 0 --cs 0 -s 1000000 -p '\x9f\x00'` |

The Python commands do not accept `--backend`. `--device` or `-D` selects a
HID path using `path:<hex>`; it may be omitted only when exactly one OHBP
interface is found. The positional `I2CBUS` value is the OHBP channel number,
not a Linux `/dev/i2c-*` bus. Linux-specific flags and device-node semantics
are not implied. Add `--reset-usb-on-start` to every I²C/SPI command that
performs bus I/O; `device info` remains read-only and does not reset. Actual
bus operations should only be used with identified peripherals.
The reset affects every interface on the adapter and does not reserve it from
other programs with HID access. Configure read/write access to both the selected
HID interface and its `/dev/bus/usb/BBB/DDD` node for USB reset. This project
ships no udev rule; use a narrowly scoped, administrator-managed device policy,
not world-writable device nodes.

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

The Python package implements the command parsers, library facades and direct
Linux HIDAPI access. Tests cover command parsing, fake-library behavior,
Linux USB path handling and protocol codecs; they do not prove exclusive
ownership, HIDAPI deadlines, hardware behavior or full v1 conformance.
Hardware checks remain separate and opt-in. If other language front ends are
later added, run the same CLI contract tests against them.
