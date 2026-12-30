#!/usr/bin/env sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
FIRMWARE_DIR="$REPO_ROOT/firmware"
CEEDLING_EXE="${CEEDLING_EXE:-ceedling}"

usage() {
    cat <<'EOF'
Usage: tools/validation/test-firmware.sh

Run the Ceedling unit tests and USB HID descriptor check.
Requires Ruby 3+, Ceedling 1.1.10, and Python 3.
EOF
}

case "${1:-}" in
    --help|-h)
        usage
        exit 0
        ;;
    "")
        ;;
    *)
        echo "This script does not accept test selectors; use Ceedling directly." >&2
        usage >&2
        exit 2
        ;;
esac

if [ ! -f "$FIRMWARE_DIR/project.yml" ]; then
    echo "Ceedling project file not found: $FIRMWARE_DIR/project.yml" >&2
    exit 1
fi
if ! command -v "$CEEDLING_EXE" >/dev/null 2>&1; then
    if ! command -v gem >/dev/null 2>&1; then
        echo "Ceedling is unavailable and RubyGems was not found. Install Ruby 3+ and Ceedling 1.1.10." >&2
        exit 1
    fi
    CEEDLING_EXE="$(gem env user_gemhome)/bin/ceedling"
fi
if [ ! -x "$CEEDLING_EXE" ] && ! command -v "$CEEDLING_EXE" >/dev/null 2>&1; then
    echo "Ceedling was not found. Install it with: gem install ceedling --version 1.1.10 --user-install --no-document" >&2
    exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is required for the USB descriptor check." >&2
    exit 1
fi

(
    cd "$FIRMWARE_DIR"
    "$CEEDLING_EXE" test:all
)
exec python3 "$FIRMWARE_DIR/tests/integration/tinyusb/test_usb_descriptor.py"
