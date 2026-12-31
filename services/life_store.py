"""Local storage for Axon's life tools: tasks, courses, calendar, habits, goals and wellbeing.

Everything stays in one owner-only SQLite file. Days are ``YYYY-MM-DD`` and times
are ``YYYY-MM-DDTHH:MM`` in local time, so they sort and compare as plain text.
"""

from __future__ import annotations

import os
import re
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
PERIOD_DAYS = {"week": 7, "month": 31, "year": 366}
MOODS = (1, 2, 3, 4, 5)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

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
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    teacher TEXT NOT NULL DEFAULT '',
    room TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS exams (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    course_id INTEGER REFERENCES courses(id) ON DELETE SET NULL,
    starts TEXT NOT NULL,
    room TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT '',
    quarter TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS checkins (
    day TEXT PRIMARY KEY,
    mood INTEGER,
    sleep REAL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS app_time (
    day TEXT NOT NULL,
    app TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    PRIMARY KEY (day, app)
);
CREATE TABLE IF NOT EXISTS reminded (
    what TEXT PRIMARY KEY,
    day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_limits (
    app TEXT PRIMARY KEY,
    minutes INTEGER NOT NULL
);
"""

_ADDED_COLUMNS = (
    ("events", "course_id", "INTEGER REFERENCES courses(id) ON DELETE CASCADE"),
    ("habits", "period", "TEXT NOT NULL DEFAULT 'week'"),
)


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


def period_start(day: date, period: str) -> date:
    """First day of the week, month or year that holds *day*."""
    if period == "week":
        return _week_start(day)
    return day.replace(day=1) if period == "month" else day.replace(month=1, day=1)


def quarter_of(day: date) -> str:
    """The quarter holding *day*, such as ``2027-Q1``."""
    return f"{day.year}-Q{(day.month + 2) // 3}"


def move_quarter(quarter: str, step: int) -> str:
    """The quarter *step* quarters after *quarter*."""
    match = re.fullmatch(r"(\d{4})-Q([1-4])", quarter)
    if not match:
        raise ValueError(f"Not a quarter: {quarter}")
    year, index = divmod(int(match[1]) * 4 + int(match[2]) - 1 + step, 4)
    return f"{year:04}-Q{index + 1}"


def parse_day(words: str, today: date) -> date | None:
    """The day named by ``today``, ``tomorrow``, a weekday or ``YYYY-MM-DD``, else None.

    A weekday is the next one after *today*.
    """
    words = words.strip().lower()
    if words in ("today", "tonight"):
        return today
    if words == "tomorrow":
        return today + timedelta(days=1)
    if words in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(words) - today.weekday() - 1) % 7 + 1)
    try:
        return date.fromisoformat(words)
    except ValueError:
        return None


def parse_task(line: str, today: date) -> dict[str, Any]:
    """Read ``essay by friday #Biology !high`` as arguments for :meth:`LifeStore.add_task`."""
    found: dict[str, Any] = {}
    if match := re.search(r"(?:^|\s)!(high|low)\b", line, re.IGNORECASE):
        found["priority"] = 1 if match[1].lower() == "high" else 3
        line = line[: match.start()] + line[match.end() :]
    if match := re.search(r"(?:^|\s)#(\S+)", line):
        found["project"] = match[1].replace("_", " ")
        line = line[: match.start()] + line[match.end() :]
    line = " ".join(line.split())
    match = re.search(r"^(.+?)\s+(?:(?:by|due|on|for)\s+)?(\S+)$", line, re.IGNORECASE)
    if match and (day := parse_day(match[2], today)):
        found["due"] = day.isoformat()
        line = match[1]
    return {"title": line, **found}


class LifeStore:
    """Everything the Today app saves, one short-lived connection per call."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path or AXON_DIR / "life.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Personal data: create it owner-only before SQLite opens it.
        os.close(os.open(self.db_path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(self.db_path, 0o600)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            for table, column, kind in _ADDED_COLUMNS:
                known = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                if column not in known:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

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

    def update_task(
        self,
        task_id: int,
        title: str,
        due: str | date | None = None,
        priority: int = 2,
        project: str = "",
        area: str = "",
    ) -> None:
        """Replace everything about a task except whether it is finished."""
        if priority not in PRIORITIES:
            raise ValueError(f"Priority must be one of {PRIORITIES}")
        values = (_text(title), _day(due) if due else None, priority, project.strip(), _area(area))
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET title = ?, due = ?, priority = ?, project = ?, area = ? "
                "WHERE id = ?",
                (*values, task_id),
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
        course_id: int | None = None,
    ) -> int:
        """Add an event. A weekly one repeats up to and including the day *until*.

        One with a *course_id* is a class of that course and is deleted with it.
        """
        start, end = _time(starts), _time(ends)
        if end <= start:
            raise ValueError("The event must end after it starts")
        return self._insert(
            "INSERT INTO events (title, starts, ends, weekly, until, area, course_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                _text(title),
                start,
                end,
                int(weekly),
                _day(until) if until else None,
                _area(area),
                course_id,
            ),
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

    # Courses and exams ------------------------------------------------------

    def add_course(self, name: str, teacher: str = "", room: str = "") -> int:
        """Add a course. Its assignments are the tasks whose project is its name."""
        name = _text(name)
        if self._rows("SELECT id FROM courses WHERE name = ?", (name,)):
            raise ValueError(f"There is already a course called {name}")
        return self._insert(
            "INSERT INTO courses (name, teacher, room) VALUES (?, ?, ?)",
            (name, teacher.strip(), room.strip()),
        )

    def delete_course(self, course_id: int) -> None:
        """Delete a course and its classes. Its tasks and exams stay."""
        with self._connect() as conn:
            conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))

    def courses(self) -> list[dict[str, Any]]:
        """Courses by name, with how many assignments are ``open`` and ``done``."""
        return self._rows(
            "SELECT courses.*, COUNT(tasks.id) - COUNT(tasks.done_at) AS open, "
            "COUNT(tasks.done_at) AS done FROM courses "
            "LEFT JOIN tasks ON tasks.project = courses.name GROUP BY courses.id ORDER BY name"
        )

    def add_exam(
        self, title: str, starts: str | datetime, course_id: int | None = None, room: str = ""
    ) -> int:
        """Add an exam."""
        return self._insert(
            "INSERT INTO exams (title, starts, course_id, room) VALUES (?, ?, ?, ?)",
            (_text(title), _time(starts), course_id, room.strip()),
        )

    def delete_exam(self, exam_id: int) -> None:
        """Delete an exam."""
        with self._connect() as conn:
            conn.execute("DELETE FROM exams WHERE id = ?", (exam_id,))

    def exams(self, today: date | None = None) -> list[dict[str, Any]]:
        """Exams from *today* on, soonest first, then past ones, newest first."""
        found = self._rows(
            "SELECT exams.*, COALESCE(courses.name, '') AS course FROM exams "
            "LEFT JOIN courses ON courses.id = exams.course_id ORDER BY starts, exams.id"
        )
        first = (today or date.today()).isoformat()
        return [e for e in found if e["starts"] >= first] + [
            e for e in reversed(found) if e["starts"] < first
        ]

    def remind_once(self, what: str, day: str | date) -> bool:
        """True the first time *what* is asked about; notes older than a month are dropped."""
        today = date.fromisoformat(_day(day))
        with self._connect() as conn:
            old = (today - timedelta(days=31)).isoformat()
            conn.execute("DELETE FROM reminded WHERE day < ?", (old,))
            added = conn.execute(
                "INSERT OR IGNORE INTO reminded (what, day) VALUES (?, ?)",
                (what, today.isoformat()),
            )
        return added.rowcount == 1

    # Goals ------------------------------------------------------------------

    def add_goal(self, title: str, quarter: str, area: str = "") -> int:
        """Add a goal for a quarter such as ``2027-Q1``."""
        return self._insert(
            "INSERT INTO goals (title, quarter, area) VALUES (?, ?, ?)",
            (_text(title), move_quarter(quarter, 0), _area(area)),
        )

    def set_goal_progress(self, goal_id: int, progress: int) -> None:
        """Set how far a goal is, 0 to 100."""
        if not 0 <= progress <= 100:
            raise ValueError("Progress must be between 0 and 100")
        with self._connect() as conn:
            conn.execute("UPDATE goals SET progress = ? WHERE id = ?", (progress, goal_id))

    def delete_goal(self, goal_id: int) -> None:
        """Delete a goal."""
        with self._connect() as conn:
            conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))

    def goals(self, quarter: str) -> list[dict[str, Any]]:
        """Goals of a quarter, unfinished ones first."""
        return self._rows(
            "SELECT * FROM goals WHERE quarter = ? ORDER BY progress = 100, id", (quarter,)
        )

    # Habits -----------------------------------------------------------------

    def add_habit(self, name: str, per_week: int = 7, area: str = "", period: str = "week") -> int:
        """Add a habit with a target of *per_week* days in each *period*."""
        if period not in PERIOD_DAYS:
            raise ValueError(f"Unknown period: {period}")
        if not 1 <= per_week <= PERIOD_DAYS[period]:
            raise ValueError(f"The target must be between 1 and {PERIOD_DAYS[period]} days")
        return self._insert(
            "INSERT INTO habits (name, per_week, area, period) VALUES (?, ?, ?, ?)",
            (_text(name), per_week, _area(area), period),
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

    def _habit_days(self, last: date) -> dict[int, set[date]]:
        logged: dict[int, set[date]] = {}
        for row in self._rows("SELECT * FROM habit_log WHERE day <= ?", (last.isoformat(),)):
            logged.setdefault(row["habit_id"], set()).add(date.fromisoformat(row["day"]))
        return logged

    def habits(self, today: date | None = None) -> list[dict[str, Any]]:
        """Habits with this week's ticked days and the current streak.

        The streak counts days for a daily habit, and weeks, months or years for
        the others. The one still in progress never breaks it.
        """
        today = today or date.today()
        monday = _week_start(today)
        logged = self._habit_days(today)
        habits = self._rows("SELECT * FROM habits ORDER BY id")
        for habit in habits:
            days, period = logged.get(habit["id"], set()), habit["period"]
            habit["this_week"] = sorted(d.isoformat() for d in days if d >= monday)
            if period == "week" and habit["per_week"] == 7:
                hits, cursor = days, today
            else:
                starts = [period_start(d, period) for d in days]
                hits = {first for first in starts if starts.count(first) >= habit["per_week"]}
                cursor = period_start(today, period)

            def before(day: date, period: str = period, daily: bool = hits is days) -> date:
                previous = day - timedelta(days=1)
                return previous if daily else period_start(previous, period)

            if cursor not in hits:
                cursor = before(cursor)
            streak = 0
            while cursor in hits:
                streak += 1
                cursor = before(cursor)
            habit["streak"] = streak
        return habits

    def habit_report(self, first: date, last: date) -> list[dict[str, Any]]:
        """How each habit went from *first* to *last*, best first.

        ``expected`` scales the target to the length of the range.
        """
        length = (last - first).days + 1
        logged = self._habit_days(last)
        report = []
        for habit in self._rows("SELECT * FROM habits ORDER BY id"):
            done = sum(day >= first for day in logged.get(habit["id"], ()))
            typical = {"week": 7, "month": 30.4, "year": 365}[habit["period"]]
            expected = max(1, round(habit["per_week"] * length / typical))
            percent = min(100, done * 100 // expected)
            report.append({**habit, "done": done, "expected": expected, "percent": percent})
        return sorted(report, key=lambda habit: -habit["percent"])

    def habit_months(self, year: int) -> list[int]:
        """Ticks in each month of *year*, January first."""
        counts = [0] * 12
        for row in self._rows(
            "SELECT CAST(substr(day, 6, 2) AS INTEGER) AS month, COUNT(*) AS n FROM habit_log "
            "WHERE substr(day, 1, 4) = ? GROUP BY month",
            (f"{year:04}",),
        ):
            counts[row["month"] - 1] = row["n"]
        return counts

    # Check-in ---------------------------------------------------------------

    def check_in(
        self, day: str | date, mood: int | None = None, sleep: float | None = None, note: str = ""
    ) -> None:
        """Save the mood (1 to 5), hours slept and note of a day, replacing earlier ones."""
        if mood is not None and mood not in MOODS:
            raise ValueError("The mood must be between 1 and 5")
        if sleep is not None and not 0 <= sleep <= 24:
            raise ValueError("Sleep must be between 0 and 24 hours")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO checkins (day, mood, sleep, note) VALUES (?, ?, ?, ?)",
                (_day(day), mood, sleep, note.strip()),
            )

    def checkins(self, first: str | date, last: str | date) -> list[dict[str, Any]]:
        """Check-ins from *first* to *last*, newest first."""
        return self._rows(
            "SELECT * FROM checkins WHERE day BETWEEN ? AND ? ORDER BY day DESC",
            (_day(first), _day(last)),
        )

    # Time in apps -----------------------------------------------------------

    def add_app_minute(self, app: str, day: str | date) -> bool:
        """Count one more minute in *app*. True when that minute reaches its limit."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_time (day, app, minutes) VALUES (?, ?, 1) "
                "ON CONFLICT (day, app) DO UPDATE SET minutes = minutes + 1",
                (_day(day), _text(app)),
            )
            row = conn.execute(
                "SELECT app_time.minutes = app_limits.minutes AS reached FROM app_time "
                "JOIN app_limits USING (app) WHERE day = ? AND app = ?",
                (_day(day), _text(app)),
            ).fetchone()
        return bool(row and row["reached"])

    def app_minutes(self, first: str | date, last: str | date) -> list[dict[str, Any]]:
        """Minutes per app from *first* to *last* with its daily ``limit`` or None, most first."""
        return self._rows(
            "SELECT app, SUM(app_time.minutes) AS minutes, app_limits.minutes AS 'limit' "
            "FROM app_time LEFT JOIN app_limits USING (app) WHERE day BETWEEN ? AND ? "
            "GROUP BY app ORDER BY SUM(app_time.minutes) DESC, app",
            (_day(first), _day(last)),
        )

    def set_app_limit(self, app: str, minutes: int | None) -> None:
        """Set the daily limit of *app*, or remove it with None."""
        if minutes is not None and not 1 <= minutes <= 24 * 60:
            raise ValueError("A limit must be between 1 minute and 24 hours")
        with self._connect() as conn:
            conn.execute("DELETE FROM app_limits WHERE app = ?", (_text(app),))
            if minutes is not None:
                conn.execute("INSERT INTO app_limits VALUES (?, ?)", (_text(app), minutes))

    def clear_app_time(self) -> None:
        """Forget all time spent in apps. Limits stay."""
        with self._connect() as conn:
            conn.execute("DELETE FROM app_time")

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
