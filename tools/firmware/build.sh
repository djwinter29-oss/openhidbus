#!/usr/bin/env sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

set -eu

BOARD="${PICO_BOARD:-pico}"
BUILD_DIR=""
GENERATOR="${CMAKE_GENERATOR:-}"
PICO_SDK_PATH_VALUE="${PICO_SDK_PATH:-}"
FREERTOS_KERNEL_PATH_VALUE="${FREERTOS_KERNEL_PATH:-}"
GPIO_PROBE="${OHBP_EXPERIMENTAL_GPIO_PROBE:-OFF}"

usage() {
    cat <<'EOF'
Usage: tools/firmware/build.sh [options]

Options:
    --board NAME             Supported board: pico or pico2 (default: pico)
    --build-dir PATH         Build directory (default: build/firmware-NAME)
    --generator NAME         CMake generator (default: Ninja when available)
    --pico-sdk-path PATH     Override PICO_SDK_PATH
    --freertos-kernel-path PATH
                             Override firmware/third_party/FreeRTOS-Kernel
    --experimental-gpio-probe ON|OFF
                             Enable the unvalidated I2C GPIO address probe (default: OFF)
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
        --experimental-gpio-probe)
            [ "$#" -ge 2 ] || { echo "--experimental-gpio-probe requires ON or OFF." >&2; exit 2; }
            GPIO_PROBE="$2"
            shift 2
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
    pico|pico2) ;;
    *)
        echo "Unsupported board '$BOARD'; choose pico or pico2." >&2
        exit 2
        ;;
esac

case "$GPIO_PROBE" in
    ON|OFF) ;;
    *)
        echo "--experimental-gpio-probe must be ON or OFF, not '$GPIO_PROBE'." >&2
        exit 2
        ;;
esac

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
SOURCE_DIR="$REPO_ROOT/firmware"

if [ -z "$PICO_SDK_PATH_VALUE" ]; then
    PICO_SDK_PATH_VALUE="$SOURCE_DIR/third_party/pico-sdk"
fi
if [ ! -f "$PICO_SDK_PATH_VALUE/external/pico_sdk_import.cmake" ]; then
    echo "Pico SDK is not available at $PICO_SDK_PATH_VALUE." >&2
    echo "Initialize submodules or pass --pico-sdk-path." >&2
    exit 1
fi

if [ -z "$FREERTOS_KERNEL_PATH_VALUE" ]; then
    FREERTOS_KERNEL_PATH_VALUE="$SOURCE_DIR/third_party/FreeRTOS-Kernel"
fi
if [ ! -f "$FREERTOS_KERNEL_PATH_VALUE/portable/ThirdParty/GCC/RP2040/FreeRTOS_Kernel_import.cmake" ]; then
    echo "FreeRTOS-Kernel is not available at $FREERTOS_KERNEL_PATH_VALUE." >&2
    echo "Initialize submodules recursively or pass --freertos-kernel-path." >&2
    exit 1
fi
if ! command -v cmake >/dev/null 2>&1; then
    echo "cmake is required to build firmware." >&2
    exit 1
fi

if [ -z "$GENERATOR" ]; then
    if command -v ninja >/dev/null 2>&1; then
        GENERATOR="Ninja"
    else
        GENERATOR="Unix Makefiles"
    fi
fi
if [ -z "$BUILD_DIR" ]; then
    BUILD_DIR="$REPO_ROOT/build/firmware-$BOARD"
elif [ "${BUILD_DIR#/}" = "$BUILD_DIR" ]; then
    BUILD_DIR="$REPO_ROOT/$BUILD_DIR"
fi

cmake -S "$SOURCE_DIR" -B "$BUILD_DIR" -G "$GENERATOR" \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DPICO_SDK_PATH="$PICO_SDK_PATH_VALUE" \
    -DFREERTOS_KERNEL_PATH="$FREERTOS_KERNEL_PATH_VALUE" \
    -DPICO_BOARD="$BOARD" \
    -DOHBP_EXPERIMENTAL_GPIO_PROBE="$GPIO_PROBE"
cmake --build "$BUILD_DIR"
