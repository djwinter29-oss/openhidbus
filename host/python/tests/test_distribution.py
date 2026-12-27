"""Verify built distributions outside the source import path."""

import json
import os
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
from threading import Thread

import pytest


@pytest.fixture(scope="module")
def simulator_port():
    server = Path(__file__).resolve().parents[2] / "simulator" / "server.py"
    if not server.is_file():
        yield None
        return
    process = subprocess.Popen(
        [sys.executable, str(server)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    lines = Queue()
    Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        line = lines.get(timeout=10)
        assert line, "simulator failed to start"
        yield json.loads(line)["port"]
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()
        assert process.stderr is not None
        process.stderr.close()


def test_installed_wheel_and_sdist(tmp_path, simulator_port):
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
        if simulator_port is not None:
            command.append(str(simulator_port))
        subprocess.run(
            command,
            check=True,
            cwd=tmp_path,
            env=environment,
            timeout=30,
        )
        if simulator_port is None:
            continue
        script_dir = target / ("Scripts" if os.name == "nt" else "bin")
        script_name = "ohbp.exe" if os.name == "nt" else "ohbp"
        for arguments, expected in (
            (["i2cget", "-y", "0", "0x50", "0x10"], "0x10\n"),
            (["spidev_test", "--channel", "0", "--cs", "0",
              "-s", "500000", "-p", r"\x9f\x00"], "9f00\n"),
        ):
            result = subprocess.run(
                [str(script_dir / script_name), arguments[0],
                 "--simulator", str(simulator_port), *arguments[1:]],
                check=True, cwd=tmp_path, env=environment, capture_output=True,
                text=True, timeout=30,
            )
            assert result.stdout == expected
    if simulator_port is None:
        pytest.skip("installed simulator IPC checks require a checkout containing host/simulator")
