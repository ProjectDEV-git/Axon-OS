"""An installed system must not keep what casper changed in the live session."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "build" / "config" / "live-cleanup.sh"
STUB = '#!/bin/sh\necho "update-initramfs is disabled since running on read-only media"\nexit 0\n'
APT_CHECK = "usr/lib/update-notifier/apt-check"
ANACRON = "usr/sbin/anacron"
INITRAMFS = "usr/sbin/update-initramfs"
OVERRIDE = "usr/share/glib-2.0/schemas/casper.gschema.override"
PKLA = "var/lib/polkit-1/localauthority/10-vendor.d/10-live-cd.pkla"
RELEASE_CHECK = "usr/lib/ubuntu-release-upgrader/check-new-release"
CDROM = "usr/lib/systemd/system/cdrom.mount"


@pytest.fixture
def system(tmp_path):
    root = tmp_path / "root"

    def put(rel, text="original"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    put("proc/cmdline", "BOOT_IMAGE=/boot/vmlinuz root=UUID=x ro quiet splash\n")
    put(INITRAMFS, STUB)
    put(f"{INITRAMFS}.distrib").chmod(0o755)
    put(f"{APT_CHECK}.distrib")
    (root / APT_CHECK).symlink_to("/bin/true")
    put(RELEASE_CHECK).unlink()
    (root / RELEASE_CHECK).symlink_to("/bin/true")
    put(ANACRON, "the user's own version")
    put(f"{ANACRON}.distrib")
    put(OVERRIDE)
    put(PKLA)
    put(CDROM).unlink()
    (root / CDROM).symlink_to("/dev/null")
    for name in ("vmlinuz-7.0", "initrd.img-7.0", "vmlinuz-7.1"):
        put(f"boot/{name}")

    script = SCRIPT.read_text(encoding="utf-8")
    for top in ("usr/sbin", "usr/lib", "usr/share", "var", "boot", "proc"):
        script = script.replace(f"/{top}/", f"{root}/{top}/")
    (tmp_path / "script.sh").write_text(script)

    diverted = tmp_path / "diverted"
    diverted.write_text(
        "".join(f"{root}/{rel}\n" for rel in (INITRAMFS, APT_CHECK, RELEASE_CHECK, ANACRON))
    )
    divert = f"""
if [ "$1" = --listpackage ]; then
    if grep -qx "$2" "{diverted}"; then echo LOCAL; fi
    exit 0
fi
echo "dpkg-divert $*" >> "{tmp_path}/log"
sed -i "\\|^$4$|d" "{diverted}"
if [ -e "$4.distrib" ]; then mv "$4.distrib" "$4"; fi
"""
    log = tmp_path / "log"
    log.touch()
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, body in (
        ("dpkg-divert", divert),
        ("update-initramfs", f'echo "update-initramfs $*" >> "{log}"'),
        ("glib-compile-schemas", f'echo "glib-compile-schemas $*" >> "{log}"'),
    ):
        tool = tools / name
        tool.write_text(f"#!/bin/sh\n{body}\n")
        tool.chmod(0o755)

    def run(*args):
        env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"}
        subprocess.run(["sh", str(tmp_path / "script.sh"), *args], check=True, env=env)
        return log.read_text()

    return root, run


def test_upgrade_restores_tools_and_rebuilds_boot_files(system):
    root, run = system
    log = run()
    assert (root / INITRAMFS).read_text() == "original"
    assert (root / APT_CHECK).read_text() == "original"
    assert not os.path.lexists(root / RELEASE_CHECK)
    assert (root / ANACRON).read_text() == "the user's own version"
    assert "update-initramfs -u -k 7.0\n" in log
    assert "update-initramfs -c -k 7.1\n" in log
    assert "glib-compile-schemas" in log
    for leftover in (OVERRIDE, PKLA, CDROM):
        assert not os.path.lexists(root / leftover)
    assert run() == log


def test_installer_leaves_the_rebuild_to_its_own_step(system):
    root, run = system
    (root / "proc/cmdline").write_text("boot=casper quiet splash\n")
    assert "update-initramfs -" not in run("--target")
    assert (root / INITRAMFS).read_text() == "original"


def test_live_session_is_left_alone(system):
    root, run = system
    (root / "proc/cmdline").write_text("boot=casper quiet splash\n")
    assert run() == ""
    assert (root / INITRAMFS).read_text() == STUB
    assert (root / OVERRIDE).exists()
