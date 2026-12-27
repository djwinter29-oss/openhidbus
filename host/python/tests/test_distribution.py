"""Verify built distributions outside the source import path."""

import os
from pathlib import Path
import shutil
import subprocess
import sys


def test_installed_wheel_and_sdist(tmp_path):
    root = Path(__file__).resolve().parents[1]
    source = tmp_path / "source"
    source.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "README.md", "LICENSE"):
        shutil.copy2(root / name, source / name)
    for name in ("src", "tests"):
        shutil.copytree(
            root / name, source / name,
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
                sys.executable, "-m", "pip", "install", "--no-index",
                "--no-deps", "--no-build-isolation", "--target", str(target),
                str(distributions[0]),
            ],
            check=True,
            timeout=120,
        )
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(target)
        command = [sys.executable, str(root / "tests" / "installed_smoke.py"), str(target)]
        subprocess.run(
            command,
            check=True,
            cwd=tmp_path,
            env=environment,
            timeout=30,
        )
