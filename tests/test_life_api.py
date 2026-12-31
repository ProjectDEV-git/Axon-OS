"""Tasks over D-Bus and the count of time in apps."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("dbus")
pytest.importorskip("gi")

from services import context_settings
from services.axon_brain import agent_actions
from services.axon_context import life_api
from services.life_store import LifeStore

THURSDAY = date(2026, 12, 31)


class Bus:
    """Answers each D-Bus call with a value from ``replies``."""

    def __init__(self, **replies: object) -> None:
        self.replies = replies
        self.calls: list[tuple[str, tuple]] = []

    def call_async(self, _name, _path, _iface, method, _signature, args, reply, error) -> None:
        self.calls.append((method, tuple(args)))
        if method in self.replies:
            reply(self.replies[method])
        else:
            error("no such service")


@pytest.fixture
def life(tmp_path: Path) -> life_api.LifeMixin:
    made = object.__new__(life_api.LifeMixin)
    made._life = LifeStore(tmp_path / "life.db")
    made._load_config = lambda: None
    made.active_window_app = "firefox"
    made.track_app_time = True
    made.remind_due = False
    return made


def minutes(life: life_api.LifeMixin) -> int:
    return sum(a["minutes"] for a in life._life.app_minutes(date.today(), date.today()))


def test_add_and_list_tasks(life) -> None:
    today = date.today()
    reply = json.loads(life.AddTask("Essay", "tomorrow", 1, "Biology"))
    assert reply == {"ok": True, "message": "Added “Essay”, due tomorrow."}
    assert json.loads(life.AddTaskLine("call mum #Family"))["ok"]
    (essay, mum) = life._life.tasks()
    assert essay["due"] == (today + timedelta(days=1)).isoformat()
    assert (essay["priority"], essay["project"], mum["project"]) == (1, "Biology", "Family")
    assert life.ListTasks(10).splitlines() == [
        "• Essay (Biology), due tomorrow",
        "• call mum (Family), no date",
    ]
    assert life.ListTasks(1).endswith("and 1 more")


def test_a_bad_task_is_refused_with_a_reason(life) -> None:
    assert "someday" in json.loads(life.AddTask("Essay", "someday", 2, ""))["message"]
    assert not json.loads(life.AddTask("   ", "", 2, ""))["ok"]
    assert life._life.tasks() == []
    assert life.ListTasks(10) == "You have no open tasks."


@pytest.mark.parametrize(
    ("due", "expected"),
    [
        (None, "no date"),
        ("2026-12-30", "late, was due 2026-12-30"),
        ("2026-12-31", "due today"),
        ("2027-01-03", "due Sunday"),
        ("2027-01-07", "due 2027-01-07"),
    ],
)
def test_due_text(due, expected) -> None:
    assert life_api.due_text(due, THURSDAY) == expected


@pytest.mark.parametrize(
    ("replies", "counted"),
    [
        ({"GetIdletime": 0}, 1),
        ({"GetIdletime": 600_000, "IsInhibited": False}, 0),
        ({"GetIdletime": 600_000, "IsInhibited": True}, 1),
        ({}, 0),
    ],
)
def test_a_minute_counts_only_while_someone_is_there(life, replies, counted) -> None:
    life.session_bus = Bus(**replies)
    assert life._count_app()
    assert minutes(life) == counted


def test_nothing_is_counted_when_turned_off_or_without_an_app(life) -> None:
    life.session_bus = Bus(GetIdletime=0)
    life.track_app_time = False
    life._count_app()
    life.track_app_time, life.active_window_app = True, "None"
    life._count_app()
    assert life.session_bus.calls == [] and minutes(life) == 0


def test_reaching_a_limit_notifies_once(life) -> None:
    life.session_bus = Bus(GetIdletime=0, Notify=1)
    life._life.set_app_limit("firefox", 2)
    for _i in range(4):
        life._count_app()
    assert [m for m, _args in life.session_bus.calls].count("Notify") == 1


def test_reminders_come_once(life) -> None:
    store = life._life
    for title in "ABCDE":
        store.add_task(title, due="2026-12-30")
    store.add_task("Later", due="2027-01-09")
    store.add_exam("Midterm", "2026-12-31T14:00", room="B12")
    store.add_exam("Final", "2027-01-01T09:00")

    def at(hour: int, minute: int = 0) -> list[tuple[str, str]]:
        return life_api.due_reminders(store, datetime(2026, 12, 31, hour, minute))

    assert at(7, 59) == []
    summary = "Exam today: Midterm, 14:00\nExam tomorrow: Final, 09:00\nA, B, C and 2 more"
    assert at(8) == [("Due today", summary)]
    assert at(12, 59) == []
    assert at(13, 5) == [("Exam soon", "Midterm, 14:00, B12")]
    assert at(13, 6) == at(14, 1) == []


def test_the_reminder_switch(life) -> None:
    life.session_bus = Bus(Notify=1)
    life.track_app_time = False
    life._life.add_exam("Midterm", datetime.now() + timedelta(minutes=30))
    life._count_app()
    assert life.session_bus.calls == []
    life.remind_due = True
    life._count_app()
    life._count_app()
    titles = [args[3] for _method, args in life.session_bus.calls]
    assert titles.count("Exam soon") == 1


def test_the_switch_keeps_other_settings(tmp_path: Path) -> None:
    path = tmp_path / "context.json"
    assert context_settings.switch_on("track_app_time", path)
    path.write_text('{"share_clipboard": false}')
    context_settings.set_switch("track_app_time", False, path)
    assert not context_settings.switch_on("track_app_time", path)
    assert not context_settings.load_settings(path).share_clipboard


def test_cloud_models_cannot_read_tasks(monkeypatch) -> None:
    tools = agent_actions.build_registry(None)
    assert {"add_task", "list_tasks"} <= set(tools.names())
    cloud = tools.for_cloud()
    assert "add_task" in cloud.names() and "list_tasks" not in cloud.names()
    assert "list_tasks" not in cloud.describe_for_prompt()
    monkeypatch.setattr(agent_actions, "_call", lambda *_a, **_k: pytest.fail("task list was read"))
    assert cloud.run("list_tasks", {}).startswith("error: unknown tool")


def test_the_brain_tool_goes_through_dbus(monkeypatch) -> None:
    sent = []

    def call(_target, method, *args, **_kwargs):
        sent.append((method, *args))
        return '{"ok": true, "message": "Added"}'

    monkeypatch.setattr(agent_actions, "_call", call)
    tools = agent_actions.build_registry(None)
    assert tools.run("add_task", {"title": "Essay", "due": "friday", "priority": "high"}) == "Added"
    assert sent == [("AddTask", "Essay", "friday", 1, "")]
