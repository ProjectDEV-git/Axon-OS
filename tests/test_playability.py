"""Curated playability lookups and launch warnings."""

from __future__ import annotations

import json
from pathlib import Path

import playability as pb

DATA = Path(__file__).resolve().parents[1] / "data" / "gaming" / "playability.json"


def test_shipped_json_is_valid():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert "titles" in data and "by_exe_name" in data
    for raw in data["titles"].values():
        assert raw["tier"] in pb.TIERS
    for raw in data["by_exe_name"].values():
        assert raw["tier"] in pb.TIERS


def test_steam_verified_and_wont_run():
    db = pb.PlayabilityDB(DATA)
    dota = db.by_steam_app_id(570)
    assert dota.tier == "verified"
    assert dota.badge == "Verified"
    assert not dota.blocks_launch

    apex = db.by_steam_app_id("1172470")
    assert apex.tier == "wont_run"
    assert apex.blocks_launch
    assert "Easy Anti-Cheat" in (apex.anticheat or "")


def test_exe_vanguard_blocks():
    db = pb.PlayabilityDB(DATA)
    val = db.by_exe_name("/tmp/VALORANT.exe")
    assert val.tier == "wont_run"
    warn = db.launch_warning(val)
    assert warn is not None
    assert "Vanguard" in warn
    assert "bypass" in warn.lower()


def test_lookup_by_name_and_unknown():
    db = pb.PlayabilityDB(DATA)
    cyber = db.lookup("cyberpunk")
    assert cyber.tier == "playable"
    assert cyber.fix == "proton-ge"

    unknown = db.lookup("Totally Made Up Game 999")
    assert unknown.tier == "untested"
    assert db.launch_warning(unknown) is None


def test_library_badges_json_shape():
    db = pb.PlayabilityDB(DATA)
    rows = db.library_badges(["570", "1172470"])
    assert rows[0]["badge"] == "Verified"
    assert rows[1]["blocks_launch"] is True


def test_wont_run_only_with_a_named_anticheat():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    for raw in (*data["titles"].values(), *data["by_exe_name"].values()):
        assert (raw["tier"] == "wont_run") == (raw.get("reason") == "kernel_anticheat")
        assert raw["tier"] != "wont_run" or raw["anticheat"]


def test_overwatch_runs_and_counter_strike_is_native():
    db = pb.PlayabilityDB(DATA)
    assert db.lookup("Overwatch 2").tier == "verified"
    assert db.lookup("cs2").native


def test_lookup_matches_words_not_letters():
    db = pb.PlayabilityDB(DATA)
    assert db.lookup("rust").name == "Rust"
    assert db.lookup("gta v").steam_app_id == "271590"
    assert db.lookup("elden").name == "ELDEN RING"
    assert db.lookup("in").tier == "untested"
    assert db.lookup("python").tier == "untested"
    assert db.lookup("???").tier == "untested"


def test_answers_say_what_is_known():
    db = pb.PlayabilityDB(DATA)
    assert db.answer(db.lookup("portal 2")).startswith("Yes. Portal 2 has a Linux version")
    assert db.answer(db.lookup("elden ring")).startswith("Mostly. ELDEN RING runs with Proton-GE")
    assert "won't run" in db.answer(db.lookup("valorant"))
    assert "no record of Some New Game" in db.answer(db.lookup("Some New Game"))
