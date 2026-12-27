# Host command-line tools

**Status: proposed, with an initial Python frontend.** The
[Python project](../host/python/README.md) implements I²C read, write,
write-read, and a subset of i2cget/i2cset/i2ctransfer-style commands, as well
as an SPI transfer command and a spidev_test-style subset over explicitly
supplied channel providers; it does not
include a HID backend or implement all commands proposed below. OpenHIDBus
plans two host-facing layers: language
libraries provide the APIs, and command-line tools use those libraries to
let users and scripts perform common operations. The tools should feel
familiar to `i2c-tools` users without claiming to be a drop-in replacement
for every command or option.

## Boundary

The CLI MUST call the corresponding host library for discovery, capability
checks, transactions, response validation and errors. It MUST NOT duplicate
the OHBP codec, HID framing, retry policy or bus transaction implementation.
The first reference CLI will be Python and MUST use the Python host library.
The current Python syntax and output are documented in the
[Python README](../host/python/README.md); the broader proposed interface
is not yet fixed. If language-specific front ends are
later added, command names, arguments, output, exit behavior and safety rules
MUST match.

## Proposed command families

Examples are illustrative; exact option names and output formats remain
open.

| Purpose | Example |
| --- | --- |
| List discovered OHBP channels (no peripheral bus probing) | `ohbp device list` |
| Inspect one selected channel and its capabilities | `ohbp device info --device <selector>` |
| Read a byte count from an explicit I²C target | `ohbp i2c read --device <selector> --address 0x50 --length 2` |
| Write explicit bytes to an I²C target | `ohbp i2c write --device <selector> --address 0x50 --data 10ab` |
| Perform one atomic I²C write-read | `ohbp i2c write-read --device <selector> --address 0x50 --write 10 --read-length 2` |
| Perform one SPI full-duplex exchange | `ohbp spi transfer --device <selector> --cs 0 --mode 0 --max-speed 1000000 --tx 9f00` |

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

Implement the Python host library first, then build the reference CLI on
that library. Run CLI-level contract tests for command parsing, capability
errors, output, exit status, timeouts and absence of implicit retries.
Hardware-free tests should use a fake library/device; hardware checks remain
separate and opt-in. If other language front ends are later added, run the
same contract tests against them.
