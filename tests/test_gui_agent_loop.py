"""Tests for the GuiAgent multi-round loop, new ops and undo."""

import json
import threading
from types import SimpleNamespace
from unittest.mock import patch

from services.axon_gui_agent import plan as plan_mod

# Imported at module level: other test modules replace `dbus` with a stub when
# they are collected, which would break a later import of the service.
from services.axon_gui_agent.gui_agent_service import GuiAgentService


class TestPlanOps:
    def test_get_and_uri_allowed(self):
        ops, errs = plan_mod.validate_plan(
            json.dumps(
                [
                    {"type": "gsettings_get", "schema": "org.gnome.desktop.interface", "key": "k"},
                    {"type": "open_uri", "uri": "https://axonos.org"},
                ]
            )
        )
        assert len(ops) == 2 and errs == []

    def test_blocked(self):
        bad = [
            {"type": "open_uri", "uri": "file:///etc/shadow"},
            {"type": "open_uri", "uri": "https://x y"},
            {"type": "gsettings_get", "schema": "org.gnome.desktop.lockdown", "key": "k"},
        ]
        ops, errs = plan_mod.validate_plan(json.dumps(bad))
        assert ops == [] and len(errs) == 3

    def test_done_flag(self):
        assert plan_mod.parse_round("[]")[2] is True
        assert plan_mod.parse_round('{"operations": [], "done": false}')[2] is False
        assert plan_mod.parse_round("nonsense")[2] is True

    def test_safe_gvariant(self):
        assert plan_mod.is_safe_gvariant_text("'prefer-dark'")
        assert not plan_mod.is_safe_gvariant_text("'a'; rm -rf ~")
        assert not plan_mod.is_safe_gvariant_text("")


def _service(replies, settings):
    svc = GuiAgentService.__new__(GuiAgentService)
    svc._undo_lock = threading.Lock()
    svc._undo_runs = []
    prompts = []
    it = iter(replies)
    svc._ask_brain = lambda p: (prompts.append(p), next(it, "[]"))[1]
    svc._notify = lambda *a: None

    def gsettings(*args):
        if args[0] == "get":
            v = settings.get((args[1], args[2]))
            return SimpleNamespace(returncode=0 if v else 1, stdout=v or "", stderr="")
        settings[(args[1], args[2])] = args[3]
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    svc._gsettings = gsettings
    return svc, prompts


SCHEMA = "org.gnome.desktop.interface"


class TestLoop:
    def test_read_then_set_then_undo(self):
        settings = {(SCHEMA, "color-scheme"): "'default'"}
        replies = [
            json.dumps(
                {
                    "operations": [
                        {"type": "gsettings_get", "schema": SCHEMA, "key": "color-scheme"}
                    ],
                    "done": False,
                }
            ),
            json.dumps(
                [
                    {
                        "type": "gsettings_set",
                        "schema": SCHEMA,
                        "key": "color-scheme",
                        "value": "prefer-dark",
                    }
                ]
            ),
        ]
        svc, prompts = _service(replies, settings)
        with patch("subprocess.run", lambda cmd, **_kw: svc._gsettings(*cmd[1:])):
            report = svc._run("toggle dark mode")
        assert report["rounds"] == 2 and report["ok"] and report["undoable"] == 1
        assert "read org.gnome.desktop.interface color-scheme = 'default'" in prompts[1]
        out = json.loads(svc.UndoLast())
        assert out["ok"] and settings[(SCHEMA, "color-scheme")] == "'default'"
        assert json.loads(svc.UndoLast())["restored"] == []

    def test_brain_down(self):
        svc, _ = _service([], {})
        svc._ask_brain = lambda p: None
        assert svc._run("x")["error"] == "AI brain unavailable"

    def test_round_limit(self):
        loop = json.dumps({"operations": [{"type": "notify", "message": "hi"}], "done": False})
        svc, prompts = _service([loop] * 10, {})
        report = svc._run("x")
        assert report["rounds"] == svc.MAX_ROUNDS == len(prompts)


def _set(key, value):
    op = {"type": "gsettings_set", "schema": SCHEMA, "key": key, "value": value}
    return json.dumps([op])


class TestUndo:
    def _run_all(self, svc, count):
        with patch("subprocess.run", lambda cmd, **_kw: svc._gsettings(*cmd[1:])):
            return [svc._run("x") for _ in range(count)]

    def test_undo_one_run_keeps_the_others(self):
        settings = {(SCHEMA, "color-scheme"): "'default'", (SCHEMA, "gtk-theme"): "'Adwaita'"}
        svc, _ = _service([_set("color-scheme", "prefer-dark"), _set("gtk-theme", "X")], settings)
        first, second = self._run_all(svc, 2)
        assert next(iter(first)) == "undo_id"  # stays readable if the report is cut
        assert first["undo_id"] != second["undo_id"]

        out = json.loads(svc.Undo(first["undo_id"]))
        assert out["ok"] and len(out["restored"]) == 1
        assert settings[(SCHEMA, "color-scheme")] == "'default'"
        assert settings[(SCHEMA, "gtk-theme")] != "'Adwaita'"
        assert json.loads(svc.Undo(first["undo_id"]))["error"] == "nothing to undo"
        assert json.loads(svc.UndoLast())["ok"]
        assert settings[(SCHEMA, "gtk-theme")] == "'Adwaita'"

    def test_later_change_by_the_user_is_kept(self):
        settings = {(SCHEMA, "color-scheme"): "'default'"}
        svc, _ = _service([_set("color-scheme", "prefer-dark")], settings)
        (report,) = self._run_all(svc, 1)
        settings[(SCHEMA, "color-scheme")] = "'prefer-light'"
        out = json.loads(svc.Undo(report["undo_id"]))
        assert out["restored"] == [] and out["kept"] == [f"{SCHEMA} color-scheme"]
        assert settings[(SCHEMA, "color-scheme")] == "'prefer-light'"

    def test_failed_and_empty_changes_are_not_recorded(self):
        settings = {(SCHEMA, "color-scheme"): "'default'"}
        svc, _ = _service([_set("color-scheme", "prefer-dark")], settings)
        svc._apply = lambda op: (False, "refused")
        (report,) = self._run_all(svc, 1)
        assert report["undo_id"] == "" and svc._undo_runs == []

        svc, _ = _service([_set("color-scheme", "default")], settings)  # already so
        (report,) = self._run_all(svc, 1)
        assert report["ok"] and report["undo_id"] == "" and svc._undo_runs == []

    def test_only_the_last_runs_are_kept(self):
        settings = {(SCHEMA, "k"): "'start'"}
        count = GuiAgentService.MAX_UNDO_RUNS + 2
        svc, _ = _service([_set("k", f"v{i}") for i in range(count)], settings)
        reports = self._run_all(svc, count)
        assert len(svc._undo_runs) == svc.MAX_UNDO_RUNS
        assert not json.loads(svc.Undo(reports[0]["undo_id"]))["ok"]
        assert json.loads(svc.Undo(reports[-1]["undo_id"]))["ok"]
