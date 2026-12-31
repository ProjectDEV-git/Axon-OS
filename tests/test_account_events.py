"""Events from calendars connected in GNOME."""

from __future__ import annotations

from datetime import date, datetime

import pytest

gi = pytest.importorskip("gi")

from tests.gtk_helpers import load_module

accounts = load_module("axon_today_accounts", "apps/axon-today/account_events.py")


def test_without_the_bindings_there_are_no_events(monkeypatch) -> None:
    def missing(*_a: str) -> None:
        raise ValueError("Namespace ECal not available")

    monkeypatch.setattr(accounts.gi, "require_version", missing)
    assert accounts.account_events(date(2027, 1, 4), date(2027, 1, 4)) == []


def test_times_become_local_time() -> None:
    try:
        gi.require_version("ICalGLib", "3.0")
        from gi.repository import ICalGLib
    except (ImportError, ValueError):
        pytest.skip("needs gir1.2-ical-3.0")
    floating = ICalGLib.Time.new_from_string("20270104T140000")
    assert accounts.local_time(floating) == datetime(2027, 1, 4, 14, 0)
    whole_day = ICalGLib.Time.new_from_string("20270104")
    assert accounts.local_time(whole_day) == datetime(2027, 1, 4)
    utc = ICalGLib.Time.new_from_string("20270104T020000Z")
    expected = datetime.fromisoformat("2027-01-04T02:00:00+00:00").astimezone()
    assert accounts.local_time(utc) == expected.replace(tzinfo=None)
