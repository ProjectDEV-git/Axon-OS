"""An open app lights up its own taskbar key only if its launcher names its window."""

import configparser
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LAUNCHERS = [
    path
    for path in sorted((ROOT / "data" / "applications").glob("*.desktop"))
    if "AXON_APPS_DIR" in path.read_text()
]


@pytest.mark.parametrize("path", LAUNCHERS, ids=lambda path: path.stem)
def test_launcher_matches_its_window(path: Path) -> None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read(path)
    entry = parser["Desktop Entry"]
    app = re.search(r"AXON_APPS_DIR/([\w-]+)/main\.py", entry["Exec"])[1]
    source = (ROOT / "apps" / app / "main.py").read_text()
    app_id = re.search(r'application_id="([^"]+)"', source)[1]
    assert app_id in (path.stem, entry.get("StartupWMClass"))


def test_boot_check_does_not_wait_for_a_target_that_waits_for_it():
    unit = configparser.ConfigParser(interpolation=None, strict=False)
    unit.optionxform = str
    unit.read(ROOT / "build/config/axon-boot-ok.service", encoding="utf-8")
    wanted_by = unit["Install"]["WantedBy"].split()
    assert "multi-user.target" in wanted_by
    assert "graphical.target" not in unit["Unit"]["After"].split()


def test_updater_launcher_matches_its_window():
    deb = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    source = (ROOT / "system" / "axon-updater.py").read_text(encoding="utf-8")
    launcher = deb.split("axon-update.desktop", 1)[1].split("\nEOF", 1)[0]
    app_id = re.search(r'application_id="([^"]+)"', source)[1]
    assert f"StartupWMClass={app_id}" in launcher
