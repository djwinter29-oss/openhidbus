#!/usr/bin/env sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

set -eu

BOARD="${PICO_BOARD:-pico}"
BUILD_DIR=""
ELF_PATH=""
OPENOCD_EXE="${OPENOCD_EXE:-openocd}"
OPENOCD_SCRIPTS="${OPENOCD_SCRIPTS:-}"
OPENOCD_TARGET="${PICO_OPENOCD_TARGET:-}"
ADAPTER_SPEED_KHZ="${PICO_DEBUG_PROBE_SPEED_KHZ:-1000}"
DEBUG_PROBE_SERIAL="${PICO_DEBUG_PROBE_SERIAL:-}"
PICO_SDK_PATH_VALUE="${PICO_SDK_PATH:-}"
FREERTOS_KERNEL_PATH_VALUE="${FREERTOS_KERNEL_PATH:-}"
GENERATOR="${CMAKE_GENERATOR:-}"
SKIP_BUILD=0

usage() {
    cat <<'EOF'
Usage: tools/firmware/load.sh [options]

Build and flash firmware to a Pico using a CMSIS-DAP Debug Probe.

Options:
    --board NAME             Supported board: pico or pico2 (default: pico)
    --build-dir PATH         Build directory (default: build/firmware-NAME)
    --elf PATH               ELF to flash (default: board ELF in the build directory)
    --openocd-exe PATH       OpenOCD executable (default: $OPENOCD_EXE or openocd)
    --openocd-scripts PATH   OpenOCD scripts directory, e.g. Raspberry Pi OpenOCD's tcl/
    --openocd-target PATH    Target config (default: inferred from board)
    --adapter-speed-khz KHZ  Probe clock speed (default: 1000)
    --probe-serial SERIAL    Select a CMSIS-DAP probe by serial number
    --generator NAME         CMake generator
    --pico-sdk-path PATH     Override Pico SDK path
    --freertos-kernel-path PATH
                             Override FreeRTOS-Kernel path
    --skip-build             Flash an existing ELF without building
    --help                   Show this help
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --board)
            [ "$#" -ge 2 ] || { echo "--board requires a value." >&2; exit 2; }
            BOARD="$2"
            shift 2
            ;;
        --build-dir)
            [ "$#" -ge 2 ] || { echo "--build-dir requires a path." >&2; exit 2; }
            BUILD_DIR="$2"
            shift 2
            ;;
        --elf)
            [ "$#" -ge 2 ] || { echo "--elf requires a path." >&2; exit 2; }
            ELF_PATH="$2"
            shift 2
            ;;
        --openocd-exe)
            [ "$#" -ge 2 ] || { echo "--openocd-exe requires a path." >&2; exit 2; }
            OPENOCD_EXE="$2"
            shift 2
            ;;
        --openocd-scripts)
            [ "$#" -ge 2 ] || { echo "--openocd-scripts requires a path." >&2; exit 2; }
            OPENOCD_SCRIPTS="$2"
            shift 2
            ;;
        --openocd-target)
            [ "$#" -ge 2 ] || { echo "--openocd-target requires a path." >&2; exit 2; }
            OPENOCD_TARGET="$2"
            shift 2
            ;;
        --adapter-speed-khz)
            [ "$#" -ge 2 ] || { echo "--adapter-speed-khz requires a value." >&2; exit 2; }
            ADAPTER_SPEED_KHZ="$2"
            shift 2
            ;;
        --probe-serial)
            [ "$#" -ge 2 ] || { echo "--probe-serial requires a value." >&2; exit 2; }
            DEBUG_PROBE_SERIAL="$2"
            shift 2
            ;;
        --generator)
            [ "$#" -ge 2 ] || { echo "--generator requires a value." >&2; exit 2; }
            GENERATOR="$2"
            shift 2
            ;;
        --pico-sdk-path)
            [ "$#" -ge 2 ] || { echo "--pico-sdk-path requires a path." >&2; exit 2; }
            PICO_SDK_PATH_VALUE="$2"
            shift 2
            ;;
        --freertos-kernel-path)
            [ "$#" -ge 2 ] || { echo "--freertos-kernel-path requires a path." >&2; exit 2; }
            FREERTOS_KERNEL_PATH_VALUE="$2"
            shift 2
            ;;
        --skip-build)
            SKIP_BUILD=1
            shift
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

case "$BOARD" in
    pico)
        ELF_NAME="openhidbus_rp2040.elf"
        [ -n "$OPENOCD_TARGET" ] || OPENOCD_TARGET="target/rp2040.cfg"
        ;;
    pico2)
        ELF_NAME="openhidbus_rp2350.elf"
        [ -n "$OPENOCD_TARGET" ] || OPENOCD_TARGET="target/rp2350.cfg"
        ;;
    *)
        echo "Unsupported board '$BOARD'; choose pico or pico2." >&2
        exit 2
        ;;
esac

case "$ADAPTER_SPEED_KHZ" in
    ''|*[!0-9]*)
        echo "OpenOCD adapter speed must be a positive decimal integer." >&2
        exit 2
        ;;
esac
case "$ADAPTER_SPEED_KHZ" in
    *[1-9]*) ;;
    *)
        echo "OpenOCD adapter speed must be a positive decimal integer." >&2
        exit 2
        ;;
esac
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
BUILD_SCRIPT="$SCRIPT_DIR/build.sh"
if [ -z "$BUILD_DIR" ]; then
    BUILD_DIR="$REPO_ROOT/build/firmware-$BOARD"
elif [ "${BUILD_DIR#/}" = "$BUILD_DIR" ]; then
    BUILD_DIR="$REPO_ROOT/$BUILD_DIR"
fi

if [ "$SKIP_BUILD" -eq 0 ]; then
    set -- "$BUILD_SCRIPT" --board "$BOARD" --build-dir "$BUILD_DIR"
    [ -z "$GENERATOR" ] || set -- "$@" --generator "$GENERATOR"
    [ -z "$PICO_SDK_PATH_VALUE" ] || set -- "$@" --pico-sdk-path "$PICO_SDK_PATH_VALUE"
    [ -z "$FREERTOS_KERNEL_PATH_VALUE" ] ||
        set -- "$@" --freertos-kernel-path "$FREERTOS_KERNEL_PATH_VALUE"
    "$@"
fi

if [ -z "$ELF_PATH" ]; then
    ELF_PATH="$BUILD_DIR/$ELF_NAME"
elif [ "${ELF_PATH#/}" = "$ELF_PATH" ]; then
    ELF_PATH="$REPO_ROOT/$ELF_PATH"
fi
if [ ! -f "$ELF_PATH" ]; then
    echo "ELF file not found: $ELF_PATH" >&2
    exit 1
fi
if ! command -v "$OPENOCD_EXE" >/dev/null 2>&1; then
    echo "OpenOCD executable not found: $OPENOCD_EXE" >&2
    exit 1
fi

tcl_escape() {
    case "$1" in
        *"
"*|*"$(printf '\r')"*)
            echo "Unsupported newline in OpenOCD argument." >&2
            exit 1
            ;;
    esac
    printf '%s' "$1" | sed 's/[][\\{}$";[:space:]]/\\&/g'
}

ELF_PATH_TCL=$(tcl_escape "$ELF_PATH")
OPENOCD_TARGET_TCL=$(tcl_escape "$OPENOCD_TARGET")
DEBUG_PROBE_SERIAL_TCL=$(tcl_escape "$DEBUG_PROBE_SERIAL")

set -- "$OPENOCD_EXE"
if [ -n "$OPENOCD_SCRIPTS" ]; then
    set -- "$@" -s "$OPENOCD_SCRIPTS"
fi
set -- "$@" -c "echo [find $OPENOCD_TARGET_TCL]" -c shutdown
if ! "$@" >/dev/null 2>&1; then
    echo "OpenOCD '$OPENOCD_EXE' cannot find $OPENOCD_TARGET." >&2
    echo "Use an RP2350-capable OpenOCD and pass --openocd-exe/--openocd-scripts if needed." >&2
    exit 1
fi

set -- "$OPENOCD_EXE"
if [ -n "$OPENOCD_SCRIPTS" ]; then
    set -- "$@" -s "$OPENOCD_SCRIPTS"
fi
set -- "$@" -f interface/cmsis-dap.cfg
if [ -n "$DEBUG_PROBE_SERIAL" ]; then
    set -- "$@" -c "adapter serial $DEBUG_PROBE_SERIAL_TCL"
fi
set -- "$@" \
    -f "$OPENOCD_TARGET" \
    -c "adapter speed $ADAPTER_SPEED_KHZ" \
    -c "program $ELF_PATH_TCL verify reset exit"
exec "$@"
