#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Install one built openhidbus distribution into a fresh virtual environment.

The distribution is installed with the ``hid`` extra, as a user would install
it, so pip resolves the dependencies declared in its metadata. Extra
requirements, such as an oldest supported dependency, can pin that resolution.
The script then
runs ``pip check`` and confirms that the installed version matches the built
version and was derived from git.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

PATTERNS = {"wheel": "*.whl", "sdist": "*.tar.gz"}
UNDERIVED_VERSIONS = ("0.0.0-debug", "0.0.0.dev0")


def run(*command: str | Path, capture: bool = False) -> str:
    print("+", " ".join(str(part) for part in command), flush=True)
    result = subprocess.run(command, check=True, capture_output=capture, text=True)
    return result.stdout if capture else ""


def built_version(distribution: Path) -> str:
    name = distribution.name.removeprefix("openhidbus-")
    if name.endswith(".tar.gz"):
        return name.removesuffix(".tar.gz")
    return name.split("-")[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("kind", choices=PATTERNS, help="distribution type to install")
    parser.add_argument("dist_dir", type=Path, help="directory containing the built distributions")
    parser.add_argument(
        "venv", type=Path, help="virtual environment to create (replaced if present)"
    )
    parser.add_argument(
        "--github-path",
        action="store_true",
        help="append the environment's scripts directory to $GITHUB_PATH",
    )
    parser.add_argument(
        "--requirement",
        action="append",
        default=[],
        help="extra pip requirement to install with the distribution (repeatable)",
    )
    args = parser.parse_args(argv)

    distributions = sorted(args.dist_dir.glob(PATTERNS[args.kind]))
    if len(distributions) != 1:
        raise SystemExit(f"expected one {args.kind} in {args.dist_dir}, found {len(distributions)}")
    distribution = distributions[0].resolve()

    print(f"+ create virtual environment {args.venv}", flush=True)
    venv.EnvBuilder(clear=True, with_pip=True).create(args.venv)
    scripts = args.venv.resolve() / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")

    run(python, "-m", "pip", "install", f"openhidbus[hid] @ {distribution.as_uri()}", *args.requirement)
    run(python, "-m", "pip", "check")
    installed = run(
        python, "-c", "import openhidbus; print(openhidbus.__version__)", capture=True
    ).strip()
    built = built_version(distribution)
    print(f"{args.kind}: built {built}, installed {installed}", flush=True)
    if installed != built:
        raise SystemExit(f"{args.kind} version mismatch")
    if installed in UNDERIVED_VERSIONS:
        raise SystemExit(f"{args.kind} version was not derived from git")

    if args.github_path:
        with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as github_path:
            print(scripts, file=github_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
