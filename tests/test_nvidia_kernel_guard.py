"""Holding back a kernel whose prebuilt NVIDIA modules are not published yet."""

import subprocess

import pytest

from services import nvidia_kernel_guard as guard

DPKG_INSTALLED = (
    "linux-modules-nvidia-595-open-generic installed\n"
    "linux-image-generic installed\n"
    "nvidia-utils-595 installed\n"
    "linux-modules-nvidia-580-open-generic-hwe-24.04 config-files\n"
)


def policy(candidate: str) -> str:
    return f"pkg:\n  Installed: 7.0.0-44.44\n  Candidate: {candidate}\n  Version table:\n"


def compare(a: str, b: str) -> int:
    out = subprocess.run(["dpkg", "--compare-versions", a, "gt", b], check=False)
    return out.returncode


class FakeApt:
    def __init__(self, candidates, installed=DPKG_INSTALLED, held=""):
        self.candidates = candidates
        self.installed = installed
        self.held = held
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        if cmd[0] == "dpkg-query":
            return 0, self.installed
        if cmd[:2] == ["apt-cache", "policy"]:
            return 0, policy(self.candidates.get(cmd[2], "(none)"))
        if cmd[:2] == ["dpkg", "--compare-versions"]:
            return compare(cmd[2], cmd[4]), ""
        if cmd[:2] == ["apt-mark", "showhold"]:
            return 0, self.held
        if cmd[0] == "apt-mark":
            return 0, ""
        raise AssertionError(cmd)


needs_dpkg = pytest.mark.skipif(
    subprocess.run(["which", "dpkg"], capture_output=True).returncode != 0,
    reason="needs dpkg --compare-versions",
)


@pytest.mark.unit
def test_finds_only_installed_nvidia_modules_metapackages():
    assert guard.installed_modules_metapackages(FakeApt({})) == [
        "linux-modules-nvidia-595-open-generic"
    ]


@pytest.mark.unit
def test_kernel_metapackages_for_each_flavour():
    assert guard.kernel_metapackages("generic") == [
        "linux-generic",
        "linux-image-generic",
        "linux-headers-generic",
    ]
    assert guard.kernel_metapackages("generic-hwe-24.04") == [
        "linux-generic-hwe-24.04",
        "linux-image-generic-hwe-24.04",
        "linux-headers-generic-hwe-24.04",
    ]


@pytest.mark.unit
@needs_dpkg
def test_no_hold_when_kernel_and_modules_match():
    apt = FakeApt(
        {
            "linux-image-generic": "7.0.0-44.44",
            "linux-modules-nvidia-595-open-generic": "7.0.0-44.44",
        }
    )
    assert guard.holds_needed(apt) == ([], [])


@pytest.mark.unit
@needs_dpkg
def test_holds_the_kernel_when_it_is_ahead_of_the_modules():
    apt = FakeApt(
        {
            "linux-image-generic": "7.0.0-45.45",
            "linux-modules-nvidia-595-open-generic": "7.0.0-44.44",
        }
    )
    holds, reasons = guard.holds_needed(apt)
    assert holds == ["linux-generic", "linux-image-generic", "linux-headers-generic"]
    assert len(reasons) == 1 and "7.0.0-45.45" in reasons[0]


@pytest.mark.unit
def test_no_hold_without_nvidia_modules():
    apt = FakeApt(
        {"linux-image-generic": "7.0.0-45.45"}, installed="linux-image-generic installed\n"
    )
    assert guard.holds_needed(apt) == ([], [])


@pytest.mark.unit
def test_no_hold_when_a_candidate_is_missing():
    apt = FakeApt({"linux-image-generic": "7.0.0-45.45"})
    assert guard.holds_needed(apt) == ([], [])


@pytest.mark.unit
def test_hold_skips_packages_the_user_already_held_and_release_undoes_only_ours(tmp_path):
    state = tmp_path / "holds"
    apt = FakeApt({}, held="linux-generic\n")
    held = guard.hold(["linux-generic", "linux-image-generic"], apt, state)
    assert held == ["linux-image-generic"]
    assert ["apt-mark", "hold", "linux-image-generic"] in apt.calls

    assert guard.release(apt, state) == ["linux-image-generic"]
    assert ["apt-mark", "unhold", "linux-image-generic"] in apt.calls
    assert not state.exists()


@pytest.mark.unit
def test_release_without_state_does_nothing(tmp_path):
    apt = FakeApt({})
    assert guard.release(apt, tmp_path / "missing") == []
    assert apt.calls == []


@pytest.mark.unit
def test_failed_hold_writes_no_state(tmp_path):
    state = tmp_path / "holds"

    def failing(cmd):
        if cmd[:2] == ["apt-mark", "showhold"]:
            return 0, ""
        return 1, ""

    assert guard.hold(["linux-image-generic"], failing, state) == []
    assert not state.exists()
