"""build/config/verify-nvidia.sh: the NVIDIA edition build stops if the driver won't load."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "build" / "config" / "verify-nvidia.sh"
CHROOT_SETUP = ROOT / "build" / "config" / "chroot-setup.sh"
KVER = "7.0.0-44-generic"

FAKE_MODINFO = """#!/usr/bin/env bash
kver="$2"
[[ "$kver" == "${FAKE_KVER}" ]] || exit 1
if [[ "$3" != "-F" ]]; then
    [[ " ${FAKE_MODULES} " == *" $3 "* ]] && exit 0 || exit 1
fi
case "$4" in
    license) echo "${FAKE_LICENSE}" ;;
    signer) echo "${FAKE_SIGNER}" ;;
    version) echo "${FAKE_KMOD}" ;;
esac
"""

FAKE_DPKG_QUERY = """#!/usr/bin/env bash
fmt="$3"; pkg="$4"
case "$pkg" in
    axon-nvidia)
        [[ -n "${FAKE_DEPENDS}" ]] || exit 1
        echo -n "${FAKE_DEPENDS}" ;;
    nvidia-utils-*) echo -n "${FAKE_USER}" ;;
    libnvidia-gl-*:i386) echo -n "${FAKE_GL32}" ;;
    *) exit 1 ;;
esac
"""


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("modinfo", FAKE_MODINFO), ("dpkg-query", FAKE_DPKG_QUERY)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)
    modprobe = tmp_path / "modprobe.d"
    modprobe.mkdir()
    (modprobe / "nvidia-graphics-drivers.conf").write_text("blacklist nouveau\nalias nouveau off\n")
    return {
        **os.environ,
        "MODINFO": str(bin_dir / "modinfo"),
        "DPKG_QUERY": str(bin_dir / "dpkg-query"),
        "MODPROBE_DIRS": str(modprobe),
        "FAKE_KVER": KVER,
        "FAKE_MODULES": "nvidia nvidia_modeset nvidia_drm nvidia_uvm",
        "FAKE_LICENSE": "Dual MIT/GPL",
        "FAKE_SIGNER": "Canonical Ltd. Kernel Module Signing",
        "FAKE_KMOD": "595.99.02",
        "FAKE_DEPENDS": "linux-modules-nvidia-595-open-generic, nvidia-utils-595, libnvidia-gl-595",
        "FAKE_USER": "595.99.02-0ubuntu0.26.04.1",
        "FAKE_GL32": "installed",
    }


def run(env, kver=KVER, **overrides):
    return subprocess.run(
        ["bash", str(SCRIPT), kver],
        env={**env, **overrides},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.unit
def test_passes_for_matching_signed_open_modules(env):
    result = run(env)
    assert result.returncode == 0, result.stderr
    assert "OK: NVIDIA 595.99.02" in result.stdout


@pytest.mark.unit
def test_fails_when_the_iso_kernel_has_no_nvidia_modules(env):
    result = run(env, kver="7.0.0-45-generic")
    assert result.returncode == 1
    assert "nvidia is missing for 7.0.0-45-generic" in result.stderr


@pytest.mark.unit
def test_fails_when_one_module_is_missing(env):
    result = run(env, FAKE_MODULES="nvidia nvidia_modeset nvidia_drm")
    assert result.returncode == 1
    assert "nvidia_uvm is missing" in result.stderr


@pytest.mark.unit
def test_fails_for_the_closed_driver(env):
    result = run(env, FAKE_LICENSE="NVIDIA")
    assert result.returncode == 1
    assert "not the open driver" in result.stderr


@pytest.mark.unit
def test_fails_for_unsigned_modules(env):
    result = run(env, FAKE_SIGNER="")
    assert result.returncode == 1
    assert "unsigned" in result.stderr


@pytest.mark.unit
def test_fails_when_module_and_userspace_versions_differ(env):
    result = run(env, FAKE_USER="595.58.03-0ubuntu2")
    assert result.returncode == 1
    assert "595.99.02 does not match the userspace driver 595.58.03" in result.stderr


@pytest.mark.unit
def test_fails_without_32_bit_gl(env):
    result = run(env, FAKE_GL32="not-installed")
    assert result.returncode == 1
    assert "libnvidia-gl-595:i386" in result.stderr


@pytest.mark.unit
def test_fails_when_nouveau_is_not_blacklisted(env, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = run(env, MODPROBE_DIRS=str(empty))
    assert result.returncode == 1
    assert "nouveau is not blacklisted" in result.stderr


@pytest.mark.unit
def test_fails_without_axon_nvidia(env):
    result = run(env, FAKE_DEPENDS="")
    assert result.returncode == 1
    assert "axon-nvidia is not installed" in result.stderr


@pytest.mark.unit
def test_branch_follows_the_metapackage(env):
    result = run(
        env,
        FAKE_DEPENDS="linux-modules-nvidia-615-open-generic, nvidia-utils-615",
        FAKE_KMOD="615.10",
        FAKE_USER="615.10-0ubuntu1",
    )
    assert result.returncode == 0, result.stderr
    assert "Driver branch 615" in result.stdout


@pytest.mark.unit
def test_the_nvidia_edition_build_runs_the_check_on_the_iso_kernel():
    text = CHROOT_SETUP.read_text()
    assert 'verify-nvidia.sh" "$(iso_kernel_version)"' in text
