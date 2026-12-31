"""Tests for the life tools' storage."""

from __future__ import annotations

import stat
from datetime import date, timedelta
from pathlib import Path

import pytest

from services.life_store import LifeStore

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
