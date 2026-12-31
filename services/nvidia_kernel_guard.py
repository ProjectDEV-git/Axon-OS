"""Keep the kernel and Ubuntu's prebuilt NVIDIA modules in step during updates.

Ubuntu publishes ``linux-generic`` and ``linux-modules-nvidia-<branch>-open-generic`` from
separate builds. For a few hours (sometimes longer) the archive can carry a newer kernel than
the NVIDIA modules. ``apt-get dist-upgrade`` then installs the new kernel without a driver,
GRUB boots it, nouveau is blacklisted, and the desktop comes up on software rendering.

Before the upgrade, ``holds_needed`` compares the candidate versions of each kernel
metapackage with the NVIDIA modules metapackage that follows it. Both carry the kernel ABI
version (``7.0.0-44.44``), so they must be equal. When the kernel is ahead, its metapackages
are held for this run and released afterwards; the next run picks the kernel up once the
modules are published.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path

Runner = Callable[[list[str]], tuple[int, str]]

STATE_FILE = Path("/var/lib/axon/nvidia-kernel-holds")

_MODULES_META_RE = re.compile(
    r"^linux-modules-nvidia-[0-9]+(?:-open|-server|-server-open)?-(generic(?:-hwe-[0-9]{2}\.[0-9]{2})?)$"
)


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return proc.returncode, proc.stdout


def installed_modules_metapackages(run: Runner = _run) -> list[str]:
    """Installed ``linux-modules-nvidia-*-generic[-hwe-XX.YY]`` metapackages."""
    code, out = run(["dpkg-query", "-W", "-f", "${Package} ${db:Status-Status}\n"])
    if code != 0:
        return []
    found = []
    for line in out.splitlines():
        name, _, status = line.partition(" ")
        if status.strip() == "installed" and _MODULES_META_RE.match(name):
            found.append(name)
    return sorted(found)


def kernel_metapackages(flavour: str) -> list[str]:
    """The kernel metapackages for a flavour (``generic`` or ``generic-hwe-24.04``)."""
    return [f"linux-generic{flavour[7:]}", f"linux-image-{flavour}", f"linux-headers-{flavour}"]


def candidate_version(package: str, run: Runner = _run) -> str | None:
    code, out = run(["apt-cache", "policy", package])
    if code != 0:
        return None
    for line in out.splitlines():
        key, _, value = line.strip().partition(":")
        if key == "Candidate":
            value = value.strip()
            return None if value in ("", "(none)") else value
    return None


def version_newer(a: str, b: str, run: Runner = _run) -> bool:
    """True when Debian version ``a`` is newer than ``b``."""
    code, _ = run(["dpkg", "--compare-versions", a, "gt", b])
    return code == 0


def holds_needed(run: Runner = _run) -> tuple[list[str], list[str]]:
    """Kernel metapackages to hold this run, and a line per held kernel saying why."""
    holds: list[str] = []
    reasons: list[str] = []
    for meta in installed_modules_metapackages(run):
        flavour = _MODULES_META_RE.match(meta).group(1)  # type: ignore[union-attr]
        image_meta = f"linux-image-{flavour}"
        kernel = candidate_version(image_meta, run)
        modules = candidate_version(meta, run)
        if not kernel or not modules:
            continue
        if version_newer(kernel, modules, run):
            for pkg in kernel_metapackages(flavour):
                if pkg not in holds:
                    holds.append(pkg)
            reasons.append(
                f"{image_meta} {kernel} is ahead of {meta} {modules}; "
                "keeping the current kernel until the NVIDIA modules for it are published"
            )
    return holds, reasons


def already_held(run: Runner = _run) -> set[str]:
    code, out = run(["apt-mark", "showhold"])
    return set(out.split()) if code == 0 else set()


def hold(packages: Iterable[str], run: Runner = _run, state: Path = STATE_FILE) -> list[str]:
    """Hold the packages that are not held yet; returns the ones this call held."""
    user_held = already_held(run)
    new = [p for p in packages if p not in user_held]
    if not new:
        return []
    code, _ = run(["apt-mark", "hold", *new])
    if code != 0:
        return []
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("\n".join(new) + "\n")
    return new


def release(run: Runner = _run, state: Path = STATE_FILE) -> list[str]:
    """Undo the holds a previous ``hold`` made, including after a crash."""
    try:
        held = [p for p in state.read_text().split() if p]
    except OSError:
        return []
    if held:
        code, _ = run(["apt-mark", "unhold", *held])
        if code != 0:
            return []
    state.unlink(missing_ok=True)
    return held
