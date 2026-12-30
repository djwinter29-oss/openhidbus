#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Run the Python host checks used by the python-host CI workflow.

Install the package first, for example from host/python:

    python -m pip install -e ".[hid,test,quality]"
"""

from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2] / "host" / "python"
STEPS = ("lint", "types", "deps", "tests", "package")
MYPY_PLATFORMS = ("linux", "win32", "darwin")
MYPY_PYTHON_VERSIONS = ("3.10", "3.14")
COVERAGE_MINIMUM = 92
UNDERIVED_VERSIONS = ("0.0.0-debug", "0.0.0.dev0")
# Messages for a host without exactly one adapter; any other failure is an error.
NO_SINGLE_ADAPTER_ERRORS = (
    "no OHBP HID interfaces were found",
    "multiple OHBP adapters found",
)


def run(*command: str, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=PROJECT_DIR, env=env, check=True)


def python(*arguments: str, env: dict[str, str] | None = None) -> None:
    run(sys.executable, *arguments, env=env)


def check_lint(_args: argparse.Namespace) -> None:
    python("-m", "ruff", "check", "src", "tests")
    python("-m", "ruff", "format", "--check", "src", "tests")


def check_types(_args: argparse.Namespace) -> None:
    for platform in MYPY_PLATFORMS:
        for version in MYPY_PYTHON_VERSIONS:
            python("-m", "mypy", "--platform", platform, "--python-version", version)


def check_dependencies(args: argparse.Namespace) -> None:
    python("-m", "pip", "check")
    try:
        hid = importlib.import_module("hid")
    except ImportError as exc:
        raise SystemExit("hidapi is not installed; install openhidbus[hid]") from exc

    installed = str(getattr(hid, "__version__", ""))
    print(f"hidapi {installed}", flush=True)
    expected = args.hidapi_version
    if expected and installed != expected and not installed.startswith(f"{expected}."):
        raise SystemExit(f"expected hidapi {expected}, found {installed or 'unknown'}")


def check_tests(_args: argparse.Namespace) -> None:
    python(
        "-m",
        "pytest",
        "--cov=openhidbus",
        "--cov-report=term-missing",
        f"--cov-fail-under={COVERAGE_MINIMUM}",
    )


def distribution_version(distribution: Path) -> str:
    name = distribution.name.removeprefix("openhidbus-")
    if name.endswith(".tar.gz"):
        return name.removesuffix(".tar.gz")
    return name.split("-")[0]


def run_cli(script: Path, environment: dict[str, str], *arguments: str) -> tuple[int, str]:
    print("+", script, *arguments, flush=True)
    result = subprocess.run(
        [str(script), *arguments],
        cwd=PROJECT_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(result.stdout + result.stderr, end="", flush=True)
    return result.returncode, result.stdout + result.stderr


def check_native_cli(script: Path, environment: dict[str, str]) -> None:
    """Run read-only device commands through the native HIDAPI backend.

    Hosts without an adapter must report that none was found. These commands
    only enumerate and read adapter information; they never send bus Output or
    a System Reset.
    """
    status, output = run_cli(script, environment, "device", "list")
    if status != 0 or "candidates" not in output:
        raise SystemExit(
            f"ohbp device list failed with the native HID backend (exit status {status})"
        )
    status, output = run_cli(script, environment, "device", "info")
    if status != 0 and not (
        status == 1 and any(message in output for message in NO_SINGLE_ADAPTER_ERRORS)
    ):
        raise SystemExit(
            f"ohbp device info failed with the native HID backend (exit status {status})"
        )


def check_installed(name: str, distribution: Path, target: Path) -> None:
    python("-m", "pip", "install", "--no-deps", "--target", str(target), str(distribution))
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(target)
    # pip --target uses the home scheme, including bin on Windows.
    script = target / "bin" / ("ohbp.exe" if os.name == "nt" else "ohbp")
    run(str(script), "--help", env=environment)
    python(str(Path("tests") / "installed_smoke.py"), str(target), env=environment)
    check_native_cli(script, environment)
    installed = subprocess.run(
        [sys.executable, "-c", "import openhidbus; print(openhidbus.__version__)"],
        cwd=PROJECT_DIR,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    built = distribution_version(distribution)
    print(f"{name}: built {built}, installed {installed}", flush=True)
    if installed != built:
        raise SystemExit(f"{name} version mismatch")
    if installed in UNDERIVED_VERSIONS:
        raise SystemExit(f"{name} version was not derived from git")


def check_package(args: argparse.Namespace) -> None:
    with tempfile.TemporaryDirectory(prefix="ohbp-package-") as temporary:
        root = Path(temporary)
        dist = root / "dist"
        build = ["-m", "build", "--outdir", str(dist)]
        if args.no_build_isolation:
            build.append("--no-isolation")
        python(*build)
        for name, pattern in (("wheel", "*.whl"), ("sdist", "*.tar.gz")):
            distributions = sorted(dist.glob(pattern))
            if len(distributions) != 1:
                raise SystemExit(f"expected one {name}, found {len(distributions)}")
            check_installed(name, distributions[0], root / f"ohbp-{name}")


CHECKS = {
    "lint": check_lint,
    "types": check_types,
    "deps": check_dependencies,
    "tests": check_tests,
    "package": check_package,
}


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the Python host checks: lint (ruff), types (mypy for each supported "
            "platform and Python bound), deps (pip check and HIDAPI version), tests "
            "(pytest with coverage) and package (build, isolated install, smoke test and "
            "read-only native device commands)."
        )
    )
    parser.add_argument(
        "steps",
        nargs="*",
        metavar="STEP",
        help=f"checks to run, in order; one or more of {', '.join(STEPS)} (default: all)",
    )
    parser.add_argument(
        "--hidapi-version",
        metavar="VERSION",
        help="require the installed hidapi binding to match this version prefix, e.g. 0.15",
    )
    parser.add_argument(
        "--no-build-isolation",
        action="store_true",
        help="build with the installed build backend instead of an isolated environment",
    )
    args = parser.parse_args(argv)
    unknown = [step for step in args.steps if step not in CHECKS]
    if unknown:
        parser.error(f"unknown step: {', '.join(unknown)}; choose from {', '.join(STEPS)}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(argv)
    for step in args.steps or STEPS:
        print(f"== {step} ==", flush=True)
        try:
            CHECKS[step](args)
        except subprocess.CalledProcessError as exc:
            print(f"{step} failed with exit code {exc.returncode}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
