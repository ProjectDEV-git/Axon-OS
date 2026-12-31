"""axon-darling-run finds the program inside a .app and refuses Apple Silicon-only ones."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "axon-darling-run"
INTEL = bytes.fromhex("cffaedfe07000001030000000200000000000000000000000000000000000000")
ARM = bytes.fromhex("cffaedfe0c000001000000000200000000000000000000000000000000000000")


def app(folder: Path, program: bytes, executable: str = "Demo") -> Path:
    bundle = folder / "Demo.app"
    (bundle / "Contents/MacOS").mkdir(parents=True)
    (bundle / "Contents/MacOS/Demo").write_bytes(program)
    (bundle / "Contents/Info.plist").write_bytes(
        plistlib.dumps({"CFBundleExecutable": executable}, fmt=plistlib.FMT_BINARY)
    )
    return bundle


def run(tmp_path: Path, target: Path) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "darling").write_text('#!/bin/sh\necho "$@"\n')
    (fake / "notify-send").write_text("#!/bin/sh\n")
    for tool in fake.iterdir():
        tool.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    return subprocess.run(
        ["sh", str(SCRIPT), str(target), "--flag"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_starts_the_program_inside_the_bundle(tmp_path: Path) -> None:
    bundle = app(tmp_path, INTEL)
    assert run(tmp_path, bundle).stdout.strip() == f"exec {bundle}/Contents/MacOS/Demo --flag"


@pytest.mark.skipif(shutil.which("file") is None, reason="file is not installed")
def test_refuses_apple_silicon(tmp_path: Path) -> None:
    result = run(tmp_path, app(tmp_path, ARM))
    assert result.returncode == 1
    assert "Apple Silicon" in result.stderr


def test_refuses_a_path_outside_the_bundle(tmp_path: Path) -> None:
    result = run(tmp_path, app(tmp_path, INTEL, "../../evil"))
    assert result.returncode == 1
    assert "not a Mac app" in result.stderr
