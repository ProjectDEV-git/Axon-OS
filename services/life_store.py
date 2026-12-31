"""Local storage for Axon's life tools: tasks, calendar, habits, focus and balance.

Everything stays in one owner-only SQLite file. Days are ``YYYY-MM-DD`` and times
are ``YYYY-MM-DDTHH:MM`` in local time, so they sort and compare as plain text.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

_here = str(Path(__file__).resolve().parent)
if _here not in sys.path:
    sys.path.insert(0, _here)
from constants import AXON_DIR

AREAS = ("study", "work", "health", "people", "play", "rest")
PRIORITIES = (1, 2, 3)  # high, normal, low
MAX_TEXT = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 2,
    due TEXT,
    done_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT '',
    starts TEXT NOT NULL,
    ends TEXT NOT NULL,
    weekly INTEGER NOT NULL DEFAULT 0,
    until TEXT
);
CREATE TABLE IF NOT EXISTS habits (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT '',
    per_week INTEGER NOT NULL DEFAULT 7
);
CREATE TABLE IF NOT EXISTS habit_log (
    habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    PRIMARY KEY (habit_id, day)
);
CREATE TABLE IF NOT EXISTS focus (
    id INTEGER PRIMARY KEY,
    area TEXT NOT NULL DEFAULT '',
    minutes INTEGER NOT NULL,
    day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ratings (
    area TEXT NOT NULL,
    day TEXT NOT NULL,
    score INTEGER NOT NULL,
    PRIMARY KEY (area, day)
);
"""


def _text(value: str) -> str:
    value = value.strip()
    if not value or len(value) > MAX_TEXT:
        raise ValueError(f"Enter between 1 and {MAX_TEXT} characters")
    return value


def _area(value: str) -> str:
    if value and value not in AREAS:
        raise ValueError(f"Unknown area: {value}")
    return value


def _day(value: str | date) -> str:
    return date.fromisoformat(str(value)).isoformat()


def _time(value: str | datetime) -> str:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return moment.replace(tzinfo=None).isoformat(timespec="minutes")


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


class LifeStore:
    """Tasks, events, habits, focus sessions and life-area ratings."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path or AXON_DIR / "life.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Personal data: create it owner-only before SQLite opens it.
        os.close(os.open(self.db_path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(self.db_path, 0o600)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open, commit or roll back, and always close (safe from any thread)."""
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _insert(self, sql: str, values: tuple[Any, ...]) -> int:
        with self._connect() as conn:
            return int(conn.execute(sql, values).lastrowid or 0)

    def _rows(self, sql: str, values: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql, values)]

    # Tasks ------------------------------------------------------------------

    def add_task(
        self,
        title: str,
        due: str | date | None = None,
        priority: int = 2,
        project: str = "",
        area: str = "",
    ) -> int:
        """Add a task. *project* is free text, for example a course name."""
        if priority not in PRIORITIES:
            raise ValueError(f"Priority must be one of {PRIORITIES}")
        return self._insert(
            "INSERT INTO tasks (title, due, priority, project, area) VALUES (?, ?, ?, ?, ?)",
            (_text(title), _day(due) if due else None, priority, project.strip(), _area(area)),
        )

    def set_task_done(self, task_id: int, done: bool = True) -> None:
        """Finish a task, or reopen it."""
        stamp = _time(datetime.now()) if done else None
        with self._connect() as conn:
            conn.execute("UPDATE tasks SET done_at = ? WHERE id = ?", (stamp, task_id))

    def delete_task(self, task_id: int) -> None:
        """Delete a task for good."""
        with self._connect() as conn:
            conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    def tasks(self, done: bool = False) -> list[dict[str, Any]]:
        """Open tasks by due day then priority, or finished ones, newest first."""
        if done:
            return self._rows("SELECT * FROM tasks WHERE done_at IS NOT NULL ORDER BY done_at DESC")
        return self._rows(
            "SELECT * FROM tasks WHERE done_at IS NULL ORDER BY due IS NULL, due, priority, id"
        )

    # Calendar ---------------------------------------------------------------

    def add_event(
        self,
        title: str,
        starts: str | datetime,
        ends: str | datetime,
        weekly: bool = False,
        until: str | date | None = None,
        area: str = "",
    ) -> int:
        """Add an event. A weekly one repeats up to and including the day *until*."""
        start, end = _time(starts), _time(ends)
        if end <= start:
            raise ValueError("The event must end after it starts")
        return self._insert(
            "INSERT INTO events (title, starts, ends, weekly, until, area) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (_text(title), start, end, int(weekly), _day(until) if until else None, _area(area)),
        )

    def delete_event(self, event_id: int) -> None:
        """Delete an event, including every repeat of a weekly one."""
        with self._connect() as conn:
            conn.execute("DELETE FROM events WHERE id = ?", (event_id,))

    def events(self, first: str | date, last: str | date) -> list[dict[str, Any]]:
        """Events touching the days *first* to *last*, with weekly ones expanded."""
        window_start = datetime.fromisoformat(_day(first))
        window_end = datetime.fromisoformat(_day(last)) + timedelta(days=1)
        found = []
        for row in self._rows("SELECT * FROM events WHERE starts < ?", (_time(window_end),)):
            start = datetime.fromisoformat(row["starts"])
            length = datetime.fromisoformat(row["ends"]) - start
            if row["weekly"]:
                # Jump to the first repeat that has not ended before the window.
                weeks = (window_start - start - length) // timedelta(weeks=1) + 1
                start += timedelta(weeks=max(0, weeks))
            while start < window_end:
                if row["weekly"] and row["until"] and start.date().isoformat() > row["until"]:
                    break
                if start + length > window_start:
                    found.append({**row, "starts": _time(start), "ends": _time(start + length)})
                if not row["weekly"]:
                    break
                start += timedelta(weeks=1)
        return sorted(found, key=lambda event: (event["starts"], event["id"]))

    # Habits -----------------------------------------------------------------

    def add_habit(self, name: str, per_week: int = 7, area: str = "") -> int:
        """Add a habit with a target of *per_week* days."""
        if not 1 <= per_week <= 7:
            raise ValueError("The weekly target must be between 1 and 7 days")
        return self._insert(
            "INSERT INTO habits (name, per_week, area) VALUES (?, ?, ?)",
            (_text(name), per_week, _area(area)),
        )

    def set_habit(self, habit_id: int, day: str | date, done: bool = True) -> None:
        """Tick or untick a habit for one day."""
        sql = (
            "INSERT OR IGNORE INTO habit_log (habit_id, day) VALUES (?, ?)"
            if done
            else "DELETE FROM habit_log WHERE habit_id = ? AND day = ?"
        )
        with self._connect() as conn:
            conn.execute(sql, (habit_id, _day(day)))

    def delete_habit(self, habit_id: int) -> None:
        """Delete a habit and its history."""
        with self._connect() as conn:
            conn.execute("DELETE FROM habits WHERE id = ?", (habit_id,))

    def habits(self, today: date | None = None) -> list[dict[str, Any]]:
        """Habits with this week's ticked days and the current streak.

        The streak counts days for a daily habit and weeks for the others. The
        day or week still in progress never breaks it.
        """
        today = today or date.today()
        monday = _week_start(today)
        logged: dict[int, set[date]] = {}
        for row in self._rows("SELECT * FROM habit_log WHERE day <= ?", (today.isoformat(),)):
            logged.setdefault(row["habit_id"], set()).add(date.fromisoformat(row["day"]))
        habits = self._rows("SELECT * FROM habits ORDER BY id")
        for habit in habits:
            days = logged.get(habit["id"], set())
            habit["this_week"] = sorted(d.isoformat() for d in days if d >= monday)
            if habit["per_week"] == 7:
                hits, step, cursor = days, timedelta(days=1), today
            else:
                weeks = [_week_start(d) for d in days]
                hits = {w for w in weeks if weeks.count(w) >= habit["per_week"]}
                step, cursor = timedelta(weeks=1), monday
            if cursor not in hits:
                cursor -= step
            streak = 0
            while cursor in hits:
                streak += 1
                cursor -= step
            habit["streak"] = streak
        return habits

    # Focus and balance ------------------------------------------------------

    def log_focus(self, minutes: int, area: str = "", day: str | date | None = None) -> int:
        """Record a finished focus session."""
        if not 1 <= minutes <= 24 * 60:
            raise ValueError("A focus session must be between 1 minute and 24 hours")
        return self._insert(
            "INSERT INTO focus (minutes, area, day) VALUES (?, ?, ?)",
            (minutes, _area(area), _day(day or date.today())),
        )

    def rate_area(self, area: str, score: int, day: str | date | None = None) -> None:
        """Rate how an area of life is going, 1 to 10. A second rating that day replaces it."""
        if area not in AREAS:
            raise ValueError(f"Unknown area: {area}")
        if not 1 <= score <= 10:
            raise ValueError("The score must be between 1 and 10")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ratings (area, day, score) VALUES (?, ?, ?)",
                (area, _day(day or date.today()), score),
            )

    def balance(self, today: date | None = None) -> dict[str, dict[str, Any]]:
        """Per area: the latest rating (None if never rated) and this week's focus minutes."""
        today = today or date.today()
        result: dict[str, dict[str, Any]] = {a: {"score": None, "minutes": 0} for a in AREAS}
        for row in self._rows(
            "SELECT area, score FROM ratings WHERE day <= ? ORDER BY day", (today.isoformat(),)
        ):
            result[row["area"]]["score"] = row["score"]
        for row in self._rows(
            "SELECT area, SUM(minutes) AS minutes FROM focus "
            "WHERE area != '' AND day BETWEEN ? AND ? GROUP BY area",
            (_week_start(today).isoformat(), today.isoformat()),
        ):
            result[row["area"]]["minutes"] = row["minutes"]
        return result
