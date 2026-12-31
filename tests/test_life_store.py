"""Tests for the life tools' storage."""

from __future__ import annotations

import sqlite3
import stat
from datetime import date, timedelta
from pathlib import Path

import pytest

from services.life_store import LifeStore, move_quarter, parse_day, parse_task, quarter_of

THURSDAY = date(2026, 12, 31)


@pytest.fixture
def store(tmp_path: Path) -> LifeStore:
    return LifeStore(tmp_path / "axon" / "life.db")


def test_file_is_private_and_survives_reopening(store: LifeStore) -> None:
    store.add_task("Essay")
    assert stat.S_IMODE(store.db_path.stat().st_mode) == 0o600
    assert [t["title"] for t in LifeStore(store.db_path).tasks()] == ["Essay"]


def test_tasks_sort_by_due_then_priority_and_can_be_reopened(store: LifeStore) -> None:
    store.add_task("Someday")
    store.add_task("Low", due="2027-01-05", priority=3)
    urgent = store.add_task("High", due="2027-01-05", priority=1, project="Biology", area="study")
    store.add_task("Sooner", due=date(2027, 1, 2))
    assert [t["title"] for t in store.tasks()] == ["Sooner", "High", "Low", "Someday"]
    store.set_task_done(urgent)
    assert [t["title"] for t in store.tasks(done=True)] == ["High"]
    store.set_task_done(urgent, False)
    assert len(store.tasks()) == 4
    store.delete_task(urgent)
    assert len(store.tasks()) == 3


def test_weekly_event_repeats_until_its_last_day(store: LifeStore) -> None:
    store.add_event(
        "Maths", "2026-11-02T09:00", "2026-11-02T10:00", weekly=True, until="2027-01-11"
    )
    store.add_event("Dentist", "2027-01-05T14:00", "2027-01-05T14:30")
    found = store.events("2027-01-04", "2027-01-31")
    assert [(e["title"], e["starts"]) for e in found] == [
        ("Maths", "2027-01-04T09:00"),
        ("Dentist", "2027-01-05T14:00"),
        ("Maths", "2027-01-11T09:00"),
    ]
    assert store.events("2026-10-01", "2026-11-01") == []


def test_overnight_event_shows_on_both_days(store: LifeStore) -> None:
    store.add_event("Shift", "2027-01-04T22:00", "2027-01-05T06:00", weekly=True)
    assert store.events("2027-01-04", "2027-01-04")[0]["starts"] == "2027-01-04T22:00"
    assert store.events("2027-01-12", "2027-01-12")[0]["starts"] == "2027-01-11T22:00"
    assert store.events("2027-01-06", "2027-01-06") == []


def test_daily_streak_is_not_broken_by_today(store: LifeStore) -> None:
    habit = store.add_habit("Read")
    for back in (1, 2, 3, 5):
        store.set_habit(habit, THURSDAY - timedelta(days=back))
    assert store.habits(THURSDAY)[0]["streak"] == 3
    store.set_habit(habit, THURSDAY)
    store.set_habit(habit, THURSDAY)
    assert store.habits(THURSDAY)[0]["streak"] == 4
    store.set_habit(habit, THURSDAY, False)
    assert store.habits(THURSDAY + timedelta(days=1))[0]["streak"] == 0


def test_weekly_target_streak_counts_weeks(store: LifeStore) -> None:
    habit = store.add_habit("Gym", per_week=2)
    for day in ("2026-12-15", "2026-12-17", "2026-12-21", "2026-12-26", "2026-12-29"):
        store.set_habit(habit, day)
    [row] = store.habits(THURSDAY)
    assert row["streak"] == 2
    assert row["this_week"] == ["2026-12-29"]
    store.delete_habit(habit)
    assert store.habits(THURSDAY) == []


def test_balance_uses_latest_rating_and_this_weeks_focus(store: LifeStore) -> None:
    store.rate_area("rest", 3, "2026-12-01")
    store.rate_area("rest", 6, "2026-12-30")
    store.rate_area("rest", 7, "2026-12-30")
    store.log_focus(25, "study", "2026-12-28")
    store.log_focus(50, "study", THURSDAY)
    store.log_focus(25, "study", "2026-12-27")
    store.log_focus(25)
    balance = store.balance(THURSDAY)
    assert balance["rest"] == {"score": 7, "minutes": 0}
    assert balance["study"] == {"score": None, "minutes": 75}


def test_bad_input_is_refused(store: LifeStore) -> None:
    for call in (
        lambda: store.add_task("  "),
        lambda: store.add_task("x", due="tomorrow"),
        lambda: store.add_task("x", priority=9),
        lambda: store.add_task("x", area="money"),
        lambda: store.add_event("x", "2027-01-01T10:00", "2027-01-01T10:00"),
        lambda: store.add_habit("x", per_week=0),
        lambda: store.log_focus(0),
        lambda: store.rate_area("rest", 11),
    ):
        with pytest.raises(ValueError):
            call()
    assert store.tasks() == []


def test_a_task_can_be_edited(store: LifeStore) -> None:
    task = store.add_task("Esay", due="2027-01-05")
    store.set_task_done(task)
    store.update_task(task, "Essay", priority=1, project="Biology", area="study")
    (found,) = store.tasks(done=True)
    assert (found["title"], found["due"], found["priority"]) == ("Essay", None, 1)
    assert (found["project"], found["area"]) == ("Biology", "study")
    with pytest.raises(ValueError):
        store.update_task(task, "  ")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("essay", {"title": "essay"}),
        ("essay by friday", {"title": "essay", "due": "2027-01-01"}),
        ("call mum tomorrow", {"title": "call mum", "due": "2027-01-01"}),
        ("pay rent due 2027-02-01", {"title": "pay rent", "due": "2027-02-01"}),
        ("buy gift for sam", {"title": "buy gift for sam"}),
        ("tomorrow", {"title": "tomorrow"}),
        (
            "lab report #Organic_Chemistry !HIGH today",
            {
                "title": "lab report",
                "priority": 1,
                "project": "Organic Chemistry",
                "due": "2026-12-31",
            },
        ),
    ],
)
def test_a_typed_line_becomes_a_task(line: str, expected: dict) -> None:
    assert parse_task(line, THURSDAY) == expected


def test_a_weekday_is_always_the_next_one() -> None:
    assert parse_day("Thursday", THURSDAY) == date(2027, 1, 7)
    assert parse_day("wednesday", THURSDAY) == date(2027, 1, 6)
    assert parse_day("someday", THURSDAY) is None


def test_courses_own_their_classes_but_not_their_tasks(store: LifeStore) -> None:
    course = store.add_course("Biology", "Dr Osei", "B12")
    store.add_event(
        "Biology", "2027-01-04T09:00", "2027-01-04T10:00", weekly=True, course_id=course
    )
    store.set_task_done(store.add_task("Reading", project="Biology"))
    store.add_task("Lab report", project="Biology")
    exam = store.add_exam("Midterm", "2027-02-01T09:00", course)
    assert [(c["name"], c["open"], c["done"]) for c in store.courses()] == [("Biology", 1, 1)]
    with pytest.raises(ValueError):
        store.add_course("Biology")
    store.delete_course(course)
    assert store.courses() == store.events("2027-01-04", "2027-01-04") == []
    assert len(store.tasks()) == 1
    assert [(e["id"], e["course"]) for e in store.exams(THURSDAY)] == [(exam, "")]


def test_exams_list_the_next_one_first(store: LifeStore) -> None:
    for title, day in (("Old", "2026-11-01"), ("Later", "2027-03-01"), ("Next", "2026-12-31")):
        store.add_exam(title, f"{day}T09:00")
    assert [e["title"] for e in store.exams(THURSDAY)] == ["Next", "Later", "Old"]


def test_goals_belong_to_a_quarter(store: LifeStore) -> None:
    assert quarter_of(THURSDAY) == "2026-Q4"
    assert (move_quarter("2026-Q4", 1), move_quarter("2027-Q1", -1)) == ("2027-Q1", "2026-Q4")
    done = store.add_goal("Run 5 km", "2026-Q4", "health")
    store.add_goal("Read 3 books", "2026-Q4")
    store.set_goal_progress(done, 100)
    assert [g["title"] for g in store.goals("2026-Q4")] == ["Read 3 books", "Run 5 km"]
    assert store.goals("2027-Q1") == []
    with pytest.raises(ValueError):
        store.set_goal_progress(done, 101)
    with pytest.raises(ValueError):
        store.add_goal("x", "soon")


def test_monthly_and_yearly_habits(store: LifeStore) -> None:
    month = store.add_habit("Budget", per_week=1, period="month")
    year = store.add_habit("Dentist", per_week=1, period="year")
    for day in ("2026-10-02", "2026-11-30"):
        store.set_habit(month, day)
    store.set_habit(year, "2025-05-05")
    assert [h["streak"] for h in store.habits(THURSDAY)] == [2, 1]
    store.set_habit(month, THURSDAY)
    assert store.habits(THURSDAY)[0]["streak"] == 3
    with pytest.raises(ValueError):
        store.add_habit("x", per_week=8)


def test_habit_report_ranks_habits(store: LifeStore) -> None:
    daily, weekly = store.add_habit("Read"), store.add_habit("Swim", per_week=2)
    for day in range(1, 11):
        store.set_habit(daily, date(2026, 12, day))
        store.set_habit(weekly, date(2026, 12, day))
    store.set_habit(daily, "2026-11-30")
    report = store.habit_report(date(2026, 12, 1), date(2026, 12, 28))
    assert [(h["name"], h["done"], h["expected"], h["percent"]) for h in report] == [
        ("Swim", 10, 8, 100),
        ("Read", 10, 28, 35),
    ]
    assert store.habit_months(2026)[9:] == [0, 1, 20]


def test_a_check_in_replaces_the_one_from_that_day(store: LifeStore) -> None:
    store.check_in(THURSDAY, mood=2)
    store.check_in(THURSDAY, mood=4, sleep=7.5, note=" Better ")
    store.check_in("2026-12-30", sleep=6)
    found = store.checkins("2026-12-01", THURSDAY)
    assert [(c["mood"], c["sleep"], c["note"]) for c in found] == [
        (4, 7.5, "Better"),
        (None, 6, ""),
    ]
    with pytest.raises(ValueError):
        store.check_in(THURSDAY, mood=6)


def test_app_time_reports_its_limit_once(store: LifeStore) -> None:
    store.set_app_limit("firefox", 2)
    assert [store.add_app_minute("firefox", THURSDAY) for _ in range(3)] == [False, True, False]
    store.add_app_minute("code", "2026-12-30")
    assert store.app_minutes(THURSDAY, THURSDAY) == [{"app": "firefox", "minutes": 3, "limit": 2}]
    assert [a["app"] for a in store.app_minutes("2026-12-28", THURSDAY)] == ["firefox", "code"]
    store.set_app_limit("firefox", None)
    assert store.app_minutes(THURSDAY, THURSDAY)[0]["limit"] is None
    store.clear_app_time()
    assert store.app_minutes("2026-12-28", THURSDAY) == []


def test_a_file_from_the_first_version_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "life.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT NOT NULL, area TEXT NOT NULL "
        "DEFAULT '', starts TEXT NOT NULL, ends TEXT NOT NULL, weekly INTEGER NOT NULL DEFAULT 0, "
        "until TEXT);"
        "CREATE TABLE habits (id INTEGER PRIMARY KEY, name TEXT NOT NULL, area TEXT NOT NULL "
        "DEFAULT '', per_week INTEGER NOT NULL DEFAULT 7);"
        "INSERT INTO habits (name) VALUES ('Read');"
        "INSERT INTO events (title, starts, ends) "
        "VALUES ('Old', '2026-12-31T09:00', '2026-12-31T10:00');"
    )
    conn.close()
    store = LifeStore(path)
    assert store.habits(THURSDAY)[0]["period"] == "week"
    assert store.events(THURSDAY, THURSDAY)[0]["course_id"] is None
