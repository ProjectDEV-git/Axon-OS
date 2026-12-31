"""Spaces the user can edit, and what each answer in the welcome app sets up."""

from __future__ import annotations

import json
from pathlib import Path

import purposes
import spaces
from window_routing import classify_known_app, score_model_answer

ROOT = Path(__file__).resolve().parent.parent
PALETTE = [("Code", "#5189d6"), ("Web", "#59cbcf"), ("Chat", "#64c48c"), ("Files", "#dfad49")]


def test_clean_spaces() -> None:
    pairs = [(" My  room ", "#ABCDEF"), ("my room", "#111111"), ("", "#111111"), ("Art", "red")]
    assert spaces.clean_spaces(pairs) == [("My room", "#ABCDEF"), ("Art", spaces.PLAIN_COLOR)]
    assert len(spaces.clean_spaces((f"S{i}", "#111111") for i in range(20))) == spaces.MAX_SPACES


def test_rules_follow_a_renamed_or_removed_space() -> None:
    rules = {"firefox": "Web", "gimp": "__never__"}
    assert spaces.follow_rename(rules, "Web", "Net") == {"firefox": "Net", "gimp": "__never__"}
    assert spaces.follow_rename(rules, "Web", None) == {"gimp": "__never__"}


def test_every_purpose_uses_catalog_apps() -> None:
    items = json.loads((ROOT / "data/gaming/catalog.json").read_text())["items"]
    refs = {i["id"]: i["source"].get("ref") for i in items}
    for purpose in purposes.PURPOSES:
        for item, pin in purpose.apps:
            assert pin == f"{refs[item]}.desktop"


def test_spaces_put_the_main_one_of_each_purpose_first() -> None:
    made = purposes.spaces_for(purposes.pick(["games", "code"]), PALETTE)
    assert [name for name, _color in made][:3] == ["Code", "Games", "Terminal"]
    assert dict(made)["Code"] == "#5189d6"
    everything = purposes.spaces_for(purposes.PURPOSES, PALETTE)
    assert len(everything) == spaces.MAX_SPACES
    assert {p.spaces[0] for p in purposes.PURPOSES} <= {name for name, _color in everything}


def test_taskbar_keeps_the_users_own_pins() -> None:
    current = ["axon-welcome.desktop", "install-axon-os.desktop", "mine.desktop"]
    pins = purposes.taskbar_for(purposes.pick(["code"]), current, ["vscodium"], "web.desktop")
    assert pins == [
        "web.desktop",
        purposes.FILES,
        purposes.TERMINAL,
        purposes.ASSISTANT,
        "com.vscodium.codium.desktop",
        "install-axon-os.desktop",
        "mine.desktop",
        purposes.SETTINGS,
    ]
    assert (
        purposes.taskbar_for(purposes.pick(["code"]), pins, [], "web.desktop").count(
            purposes.SETTINGS
        )
        == 1
    )


def test_windows_go_to_the_users_own_spaces() -> None:
    names = ["Play", "Side project", "web"]
    assert classify_known_app("firefox", names) == "web"
    assert classify_known_app("steam", names) is None
    assert classify_known_app("steam", ["Games"]) == "Games"
    assert classify_known_app("gimp") == "Media"
    assert score_model_answer("It fits Side project.", names) == ("Side project", 0.4)
