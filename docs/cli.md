# Host command-line tools

**Status: initial Python frontend and direct Linux HIDAPI access are implemented.** The
[Python project](../host/python/README.md) provides top-level
`i2cget`/`i2cset`/`i2ctransfer` commands, a bounded `i2cdetect`-style address
scan, a `spidev_test`-style subset, and read-only `device info`.
The CLI uses built-in HIDAPI selection, not an external provider factory.
On Linux, I²C/SPI commands open the HID adapter directly. Each requires
`--reset-usb-on-start` to explicitly reset the adapter and establish a fresh
session. Other processes are not coordinated or excluded; callers must manage
shared adapter access. Other commands and full Linux-tool compatibility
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
| Read a register from an explicit I²C target | `ohbp i2cget --reset-usb-on-start -y 0 0x50 0x10` |
| Write a register on an explicit I²C target | `ohbp i2cset --reset-usb-on-start -y 0 0x50 0x10 0xab` |
| Perform one atomic I²C write-read | `ohbp i2ctransfer --reset-usb-on-start -y 0 w1@0x50 0x10 r2` |
| Scan a legal I²C address range with write-direction probes | `ohbp i2cdetect --reset-usb-on-start -y 0` |
| Perform one SPI full-duplex exchange | `ohbp spidev_test --reset-usb-on-start --channel 0 --cs 0 -s 1000000 -p '\x9f\x00'` |

The Python commands do not accept `--backend`. `--device` or `-D` selects a HID
path using `path:<hex>`; it may be omitted only when exactly one OHBP
interface is found. The positional `I2CBUS` value is the OHBP channel number, not a
Linux `/dev/i2c-*` bus. Linux-specific flags and device-node semantics are not
implied. `device info` remains read-only and does not reset the adapter.

Each bus command's USB reset affects every interface on the adapter. It does
not reset attached peripherals or prevent other processes from opening the HID
device; do not use other programs on the adapter concurrently. Configure
read/write access to the selected HID interface and its
`/dev/bus/usb/BBB/DDD` node for USB reset. This project ships
no udev rule; use a narrowly scoped, administrator-managed device policy, not
world-writable device nodes. Only scan buses whose attached peripherals are
known to tolerate the selected address probe.

`i2cdetect` scans only seven-bit addresses `0x08` through `0x77` by default.
`--start-address` and `--end-address` narrow that range; reserved addresses
cannot be included. `--probe-mode write` is the default and issues one
write-direction address probe per address. `--probe-mode read` explicitly
selects read-direction probes; a target can hold SDA low after acknowledging
one, blocking the bus. The command never falls back between probe types or
retries. The table appears as the scan progresses, one address at a time.
`--` means no ACK, a hexadecimal cell means ACK, and `??` marks
addresses without a confirmed result when a scan stops on an error; the
interrupted probe may have executed. An ACK does not identify
a device.
Use `ohbp device info` to inspect `probe` and `read_direction_probe`; a scan
requires the corresponding feature. The default RP2350 reference firmware
advertises neither; an opt-in experimental write-probe build is described in
the [firmware README](../firmware/rp2350/README.md).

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

Every bus operation MUST identify its adapter, channel and target or address
range explicitly or through an unambiguous user configuration. Validate
advertised settings and transfer limits before submission. Never silently split
a bus transaction, round a requested speed up, or retry an operation with
uncertain completion. Display received data unambiguously and distinguish
device errors from transport failures and unknown completion.

## Safe discovery

`device list` and `device info` read the Device Identity report and channel
discovery; multiple listed channels may share an adapter. They do not scan I²C
addresses or issue bus probes. `i2cdetect` is a separate, explicit bus scan and
issues real address-probe transactions. Some targets may react to probes or
enter an unexpected state; read-direction probes can leave the bus stuck. Only
ADDRESS_NACK means an address did not respond; other errors stop the scan.

## Implementation and tests

The Python package implements the command parsers, library facades and direct
Linux HIDAPI access. Tests cover command
parsing, fake-library behavior, Linux USB path handling and
protocol codecs; they do not prove exclusion of unrelated HID clients, HIDAPI
deadlines, hardware behavior or full v1 conformance. Hardware checks remain
separate and opt-in. If other language front ends are later added, run the
same CLI contract tests against them.
