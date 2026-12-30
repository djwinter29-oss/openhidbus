# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Verify built distributions outside the source import path."""

import os
import shutil
import subprocess
import sys
from pathlib import Path


def test_installed_wheel_and_sdist(tmp_path):
    root = Path(__file__).resolve().parents[1]
    source = tmp_path / "source"
    source.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(root / name, source / name)
    for name in ("src", "tests"):
        shutil.copytree(
            root / name,
            source / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
        )
    dist = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(dist), str(source)],
        check=True,
        timeout=120,
    )

    for kind, pattern in (("wheel", "*.whl"), ("sdist", "*.tar.gz")):
        distributions = list(dist.glob(pattern))
        assert len(distributions) == 1
        target = tmp_path / kind
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--no-build-isolation",
                "--target",
                str(target),
                str(distributions[0]),
            ],
            check=True,
            timeout=120,
        )
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(target)
        script = target / "bin" / ("ohbp.exe" if os.name == "nt" else "ohbp")
        result = subprocess.run(
            [str(script), "--help"],
            check=True,
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert "usage: ohbp" in result.stdout
        command = [sys.executable, str(root / "tests" / "installed_smoke.py"), str(target)]
        subprocess.run(
            command,
            check=True,
            cwd=tmp_path,
            env=environment,
            timeout=30,
        )
