"""life_api.py — Tasks over D-Bus and time spent in apps, for the Context service.

Mixed into ``ContextService``, which already runs and already knows the focused app,
so neither needs a service of its own.
"""

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import dbus
import dbus.service
from gi.repository import GLib
from i18n import _
from life_store import LifeStore, parse_day, parse_task
from service_utils import rate_limited

logger = logging.getLogger("axon-context")

COUNT_SECONDS = 60
AWAY_MS = 120_000
INHIBIT_IDLE = 8
SUMMARY_HOUR = 8
EXAM_NOTICE = timedelta(hours=1)


def due_text(due: str | None, today: date) -> str:
    """When a task is due, in words."""
    if not due:
        return _("no date")
    day = date.fromisoformat(due)
    away = (day - today).days
    if away < 0:
        return _("late, was due {day}").format(day=due)
    if away < 2:
        return _("due tomorrow") if away else _("due today")
    return _("due {day}").format(day=f"{day:%A}" if away < 7 else due)


def list_tasks(store: LifeStore, limit: int, today: date) -> str:
    """Open tasks as text, one per line, soonest first."""
    found = store.tasks()
    lines = []
    for task in found[:limit]:
        project = f" ({task['project']})" if task["project"] else ""
        lines.append(f"• {task['title']}{project}, {due_text(task['due'], today)}")
    if len(found) > limit:
        lines.append(_("and {n} more").format(n=len(found) - limit))
    return "\n".join(lines) or _("You have no open tasks.")


def due_reminders(store: LifeStore, now: datetime) -> list[tuple[str, str]]:
    """Notifications to show at *now* as title and text. Each is returned only once."""
    today = now.date()
    exams = [(datetime.fromisoformat(e["starts"]), e) for e in store.exams(today)]
    found = []
    for starts, exam in exams:
        if now <= starts <= now + EXAM_NOTICE and store.remind_once(
            f"exam {exam['id']} {exam['starts']}", today
        ):
            place = f", {exam['room']}" if exam["room"] else ""
            found.append((_("Exam soon"), f"{exam['title']}, {starts:%H:%M}{place}"))
    if now.hour < SUMMARY_HOUR:
        return found
    lines = [
        _("Exam {day}: {title}, {time}").format(
            day=_("today") if starts.date() == today else _("tomorrow"),
            title=exam["title"],
            time=f"{starts:%H:%M}",
        )
        for starts, exam in exams
        if now <= starts and (starts.date() - today).days < 2
    ]
    tasks = [t["title"] for t in store.tasks() if t["due"] and t["due"] <= today.isoformat()]
    if tasks:
        more = len(tasks) - 3
        names = ", ".join(tasks[:3])
        lines.append(_("{tasks} and {n} more").format(tasks=names, n=more) if more > 0 else names)
    if lines and store.remind_once("summary " + today.isoformat(), today):
        found.append((_("Due today"), "\n".join(lines)))
    return found


def add_task(store: LifeStore, fields: dict[str, Any], today: date) -> str:
    """Add a task and return ``{"ok", "message"}`` as JSON."""
    try:
        store.add_task(**fields)
    except (ValueError, OSError, sqlite3.Error) as error:
        return json.dumps({"ok": False, "message": str(error)})
    message = _("Added “{title}”, {due}.").format(
        title=fields["title"].strip(), due=due_text(fields.get("due"), today)
    )
    return json.dumps({"ok": True, "message": message})


class LifeMixin(dbus.service.Object):
    """D-Bus API for tasks, and a once-a-minute count of the focused app."""

    if TYPE_CHECKING:
        session_bus: Any
        active_window_app: str
        track_app_time: bool
        remind_due: bool

        def _load_config(self) -> None: ...

    _life: LifeStore | None = None

    def _life_store(self) -> LifeStore:
        if self._life is None:
            self._life = LifeStore()
        return self._life

    @dbus.service.method("org.axonos.Context", in_signature="ssis", out_signature="s")
    @rate_limited(rate=30, window_seconds=60)
    def AddTask(self, title, due, priority, project):
        """Add a task: *due* is a day in words or ``YYYY-MM-DD`` or empty, *priority* 1 to 3."""
        today = date.today()
        day = parse_day(str(due), today)
        if str(due).strip() and day is None:
            message = _("“{due}” is not a day I know.").format(due=due)
            return json.dumps({"ok": False, "message": message})
        fields = {
            "title": str(title),
            "due": day.isoformat() if day else None,
            "priority": int(priority) or 2,
            "project": str(project),
        }
        return add_task(self._life_store(), fields, today)

    @dbus.service.method("org.axonos.Context", in_signature="s", out_signature="s")
    @rate_limited(rate=30, window_seconds=60)
    def AddTaskLine(self, line):
        """Add a task typed as one line, such as ``essay by friday #Biology !high``."""
        today = date.today()
        return add_task(self._life_store(), parse_task(str(line), today), today)

    @dbus.service.method("org.axonos.Context", in_signature="i", out_signature="s")
    @rate_limited(rate=60, window_seconds=60)
    def ListTasks(self, limit):
        """Open tasks as text, at most *limit* of them."""
        return list_tasks(self._life_store(), max(1, min(int(limit), 50)), date.today())

    def _start_app_time(self) -> None:
        GLib.timeout_add_seconds(COUNT_SECONDS, self._count_app)

    def _count_app(self) -> bool:
        """Ask whether someone is at the computer; the answer counts the minute."""
        self._load_config()
        if self.remind_due:
            try:
                for title, body in due_reminders(self._life_store(), datetime.now()):
                    self._notify(title, body)
            except (ValueError, OSError, sqlite3.Error) as error:
                logger.debug("Could not look for reminders: %s", error)
        app = self.active_window_app
        if self.track_app_time and app not in ("", "None"):
            self._ask(
                ("org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core"),
                "GetIdletime",
                (),
                lambda idle: self._on_idle(app, int(idle)),
            )
        return GLib.SOURCE_CONTINUE

    def _on_idle(self, app: str, idle: int) -> None:
        if idle < AWAY_MS:
            self._add_minute(app)
            return
        self._ask(
            ("org.gnome.SessionManager", "/org/gnome/SessionManager"),
            "IsInhibited",
            (dbus.UInt32(INHIBIT_IDLE),),
            lambda playing: self._add_minute(app) if playing else None,
        )

    def _ask(self, target: tuple[str, str], method: str, args: tuple, answer: Any) -> None:
        name, path = target
        self.session_bus.call_async(
            name,
            path,
            name,
            method,
            "u" * len(args),
            args,
            answer,
            lambda error: logger.debug("%s failed: %s", method, error),
        )

    def _add_minute(self, app: str) -> None:
        try:
            reached = self._life_store().add_app_minute(app, date.today())
        except (ValueError, OSError, sqlite3.Error) as error:
            logger.debug("Could not count time in %s: %s", app, error)
            return
        if reached:
            body = _("That was the time you set for {app} today.").format(app=app)
            self._notify(_("Time limit reached"), body)

    def _notify(self, title: str, body: str) -> None:
        self.session_bus.call_async(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
            "susssasa{sv}i",
            (
                "Axon Today",
                0,
                "axon-today",
                title,
                GLib.markup_escape_text(body),
                [],
                {},
                -1,
            ),
            lambda _id: None,
            lambda error: logger.debug("Notification failed: %s", error),
        )
