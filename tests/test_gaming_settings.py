"""Game mode settings file."""

import json

import gaming_settings
import pytest


@pytest.mark.unit
def test_defaults_when_file_is_missing(tmp_path):
    assert gaming_settings.load(tmp_path / "gaming.json") == {
        "pause_ai": True,
        "use_cloud": False,
        "pause_indexing": True,
        "steam_games": True,
        "gpu_optimisations": False,
    }


@pytest.mark.unit
def test_gpu_optimisations_writes_and_removes_user_ini(tmp_path):
    path = gaming_settings.apply_gpu_optimisations(True, config_home=tmp_path)
    assert path.is_file()
    assert "apply_gpu_optimisations" in path.read_text(encoding="utf-8")
    gaming_settings.apply_gpu_optimisations(False, config_home=tmp_path)
    assert not path.exists()


@pytest.mark.unit
def test_gpu_optimisations_never_touch_the_users_own_ini(tmp_path):
    own = tmp_path / "gamemode.ini"
    own.write_text("[general]\nrenice=10\n")
    with pytest.raises(FileExistsError):
        gaming_settings.apply_gpu_optimisations(True, config_home=tmp_path)
    gaming_settings.apply_gpu_optimisations(False, config_home=tmp_path)
    assert own.read_text() == "[general]\nrenice=10\n"


@pytest.mark.unit
def test_round_trip(tmp_path):
    path = tmp_path / "config" / "gaming.json"
    settings = gaming_settings.load(path)
    settings["use_cloud"] = True
    gaming_settings.save(path, settings)
    assert gaming_settings.load(path)["use_cloud"] is True
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.unit
@pytest.mark.parametrize("content", ["not json", "[]", '{"pause_ai": "no", "other": true}'])
def test_invalid_values_fall_back_to_defaults(tmp_path, content):
    path = tmp_path / "gaming.json"
    path.write_text(content)
    assert gaming_settings.load(path) == gaming_settings.DEFAULTS


@pytest.mark.unit
def test_valid_keys_are_kept_and_unknown_ones_dropped(tmp_path):
    path = tmp_path / "gaming.json"
    path.write_text(json.dumps({"pause_ai": False, "bogus": True}))
    assert gaming_settings.load(path) == {**gaming_settings.DEFAULTS, "pause_ai": False}
