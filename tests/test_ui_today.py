"""Today window: tasks, day plan, habits, focus timer and balance."""

from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta

import pytest

from tests.gtk_helpers import ROOT, load_module, pump, require_gtk

Gtk, Adw, GLib = require_gtk()

ui = load_module("axon_today_ui", "apps/axon-today/ui.py")
pages = sys.modules["today_pages"]
settings = sys.modules["context_settings"]

DAY = date(2026, 3, 4)


def event(starts, ends, title="x"):
    return {"title": title, "starts": starts, "ends": ends}


def layout(*events):
    return [item[1:] for item in ui.place_events(list(events), DAY)]


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    """Never read the calendars or settings of the person running the tests."""
    monkeypatch.setattr(ui, "account_events", lambda *_a: [])
    monkeypatch.setattr(settings, "CONFIG_PATH", tmp_path / "context.json")


@pytest.fixture
def store(tmp_path):
    return ui.LifeStore(tmp_path / "life.db")


@pytest.fixture
def window(store):
    win = ui.TodayWindow(store=store)
    win.present()
    pump(GLib)
    yield win
    win.close()
    pump(GLib)


def children(widget):
    child = widget.get_first_child()
    while child:
        yield child
        child = child.get_next_sibling()


def find(widget, kind):
    for child in children(widget):
        if isinstance(child, kind):
            yield child
        yield from find(child, kind)


def list_rows(listbox):
    index = 0
    while entry := listbox.get_row_at_index(index):
        yield entry
        index += 1


def press(widget, label):
    """Click the button with *label* as its text or tooltip."""
    found = [b for b in find(widget, Gtk.Button) if label in (b.get_label(), b.get_tooltip_text())]
    found[0].emit("clicked")
    pump(GLib)


def fill(dialog, *values):
    """Type *values* into the text fields of *dialog* in order."""
    for field, value in zip(find(dialog, Gtk.Entry), values, strict=False):
        field.set_text(value)


def words(widget):
    return " | ".join(label.get_label() for label in find(widget, Gtk.Label))


def open_page(window, name):
    window.open_page(name)
    pump(GLib)
    return window._pages.get_visible_child()


# Helpers ---------------------------------------------------------------------


def test_day_name():
    assert ui.day_name(DAY, DAY) == "Today"
    assert ui.day_name(DAY + timedelta(days=1), DAY) == "Tomorrow"
    assert ui.day_name(DAY - timedelta(days=1), DAY) == "Yesterday"
    assert ui.day_name(DAY + timedelta(days=3), DAY) == "Saturday"
    assert ui.day_name(DAY + timedelta(days=7), DAY) == "11 March"
    assert ui.day_name(date(2027, 1, 2), DAY) == "2 January 2027"


def test_event_span_rolls_over_midnight():
    assert ui.event_span(DAY, 9 * 60, 10 * 60) == ("2026-03-04T09:00", "2026-03-04T10:00")
    assert ui.event_span(DAY, 23 * 60, 60) == ("2026-03-04T23:00", "2026-03-05T01:00")
    assert ui.event_span(DAY, 60, 60) == ("2026-03-04T01:00", "2026-03-05T01:00")


def test_events_that_overlap_share_the_width():
    assert layout(
        event("2026-03-04T09:00", "2026-03-04T11:00"),
        event("2026-03-04T10:00", "2026-03-04T12:00"),
        event("2026-03-04T11:00", "2026-03-04T12:00"),
        event("2026-03-04T12:00", "2026-03-04T13:00"),
    ) == [(540, 660, 0, 2), (600, 720, 1, 2), (660, 720, 0, 2), (720, 780, 0, 1)]


def test_events_are_cut_at_midnight_and_never_too_short():
    assert layout(event("2026-03-03T23:00", "2026-03-04T01:00")) == [(0, 60, 0, 1)]
    assert layout(event("2026-03-04T23:00", "2026-03-05T02:00")) == [(1380, 1440, 0, 1)]
    assert layout(event("2026-03-04T23:55", "2026-03-04T23:59")) == [(1410, 1440, 0, 1)]
    assert layout() == []


# Window ----------------------------------------------------------------------


def test_add_finish_and_delete_a_task(window, store):
    window._task_entry.set_text("  Lab report ")
    window._task_area.set_selected(1)
    window._task_entry.emit("activate")
    (task,) = store.tasks()
    assert (task["title"], task["area"]) == ("Lab report", ui.AREAS[0])
    assert task["due"] == date.today().isoformat()
    assert window._task_entry.get_text() == ""

    (entry,) = list_rows(window._tasks)
    next(find(entry, Gtk.CheckButton)).set_active(True)
    assert store.tasks() == []
    window._finished.set_active(True)
    (entry,) = list_rows(window._tasks)

    press(entry, "Delete Lab report")
    window.get_visible_dialog().emit("response::cancel", "cancel")
    assert store.tasks(done=True)
    window.get_visible_dialog().emit("response::delete", "delete")
    assert store.tasks(done=True) == []


def test_a_blank_task_is_not_added(window, store):
    window._task_entry.set_text("   ")
    window._task_entry.emit("activate")
    assert store.tasks() == []


def test_a_store_problem_keeps_the_text(window, store, monkeypatch):
    def broken(*_a, **_k):
        raise ui.sqlite3.OperationalError("disk is full")

    monkeypatch.setattr(store, "add_task", broken)
    window._task_entry.set_text("Keep me")
    window._task_entry.emit("activate")
    assert window._task_entry.get_text() == "Keep me"


def test_a_store_that_cannot_open_shows_a_message(monkeypatch):
    def broken():
        raise ui.sqlite3.DatabaseError("not a database <file>")

    monkeypatch.setattr(ui, "LifeStore", broken)
    win = ui.TodayWindow()
    assert next(find(win, Adw.StatusPage)).get_title() == "Your tasks could not be opened"
    win.close()


def test_event_dialog_adds_to_the_shown_day(window, store):
    window._show_day(1)
    dialog = window.event_dialog()
    pump(GLib)
    next(find(dialog, Gtk.Entry)).set_text("Calculus")
    add = next(b for b in find(dialog, Gtk.Button) if b.get_label() == "Add")
    add.emit("clicked")
    tomorrow = date.today() + timedelta(days=1)
    (found,) = store.events(tomorrow, tomorrow)
    assert (found["title"], found["weekly"]) == ("Calculus", 0)
    assert len(list(find(window._plan, Gtk.Button))) == 1
    window._show_day(0)
    assert window._shown == date.today()


def test_priority_and_project_can_be_set_and_edited(window, store):
    window._task_entry.set_text("Esay")
    window._task_priority.set_selected(0)
    window._task_project.set_text("Biology")
    window._task_entry.emit("activate")
    (task,) = store.tasks()
    assert (task["priority"], task["project"]) == (1, "Biology")
    assert "Today · High priority · Biology" in words(window._tasks)

    (entry,) = list_rows(window._tasks)
    press(entry, "Edit Esay")
    dialog = window.get_visible_dialog()
    fill(dialog, "Essay")
    press(dialog, "Save")
    (task,) = store.tasks()
    assert (task["title"], task["priority"], task["project"]) == ("Essay", 1, "Biology")
    assert task["due"] == date.today().isoformat()


def test_account_events_are_shown_but_cannot_be_changed(window):
    day = date.today()
    found = [
        {**event(f"{day}T09:00", f"{day}T10:00", "Dentist"), "area": "", "all_day": False},
        {**event(f"{day}T00:00", f"{day}T00:00", "Holiday"), "area": "", "all_day": True},
    ]
    window._accounts_read(day, [{**e, "weekly": 0, "calendar": "Home"} for e in found])
    assert "Dentist" in words(window._plan)
    assert list(find(window._plan, Gtk.Button)) == []
    assert window._all_day.get_label() == "All day: Holiday"
    window._show_day(1)
    assert "Dentist" not in words(window._plan) and not window._all_day.get_visible()


def test_accounts_are_read_off_the_main_thread_and_only_when_old(window, monkeypatch):
    read = []
    done = ui.threading.Event()

    def slow_read(first, _last):
        read.append((first, ui.threading.current_thread() is ui.threading.main_thread()))
        done.set()
        return []

    monkeypatch.setattr(ui, "account_events", slow_read)
    window._accounts.clear()
    window._reading.clear()
    for _i in range(3):
        window._fill_plan()
    assert done.wait(5)
    while date.today() not in window._accounts:
        pump(GLib)
    window._fill_plan()
    assert read == [(date.today(), False)]


def test_the_next_exam_shows_on_the_today_page(window, store):
    assert not window._exam_note.get_visible()
    store.add_exam("Midterm", f"{date.today() + timedelta(days=1)}T09:00")
    window.refresh()
    assert window._exam_note.get_label() == "Next exam: Midterm, Tomorrow, 09:00"


def test_the_now_line_moves_without_rebuilding_the_plan(window):
    before = list(children(window._plan))
    assert window._on_minute() == GLib.SOURCE_CONTINUE
    assert list(children(window._plan)) == before


def test_habit_days(window, store):
    window._habit_entry.set_text("Read")
    window._habit_goal.set_selected(4)
    window._habit_entry.emit("activate")
    assert store.habits()[0]["per_week"] == 3
    (entry,) = list_rows(window._habits)
    keys = list(find(entry, Gtk.ToggleButton))
    weekday = date.today().weekday()
    assert [key.get_sensitive() for key in keys] == [day <= weekday for day in range(7)]
    keys[weekday].set_active(True)
    assert store.habits()[0]["this_week"] == [date.today().isoformat()]
    keys[weekday].set_active(False)
    assert store.habits()[0]["this_week"] == []


def test_habits_by_month_and_year(window, store):
    window._habit_entry.set_text("Budget")
    window._habit_goal.set_selected(ui.HABIT_TARGETS.index(("month", 1)))
    window._habit_entry.emit("activate")
    (habit,) = store.habits()
    assert (habit["period"], habit["per_week"]) == ("month", 1)
    store.set_habit(habit["id"], date.today())
    window._habit_view.set_selected(1)
    assert "1 of 1 days · 100%" in words(window._report)
    window._habit_view.set_selected(2)
    assert f"Best month: {date.today():%B}" in window._report_note.get_label()
    assert window._months.get_visible()


# Pages built on first use ----------------------------------------------------


def test_pages_are_built_when_first_opened(window):
    assert set(window._later) == {"steady", "study", "goals", "checkin", "apps"}
    for name in list(window._later):
        open_page(window, name)
        assert window._pages.get_visible_child_name() == name
    assert window._later == {}


def test_steady_shows_one_task(window, store):
    for title in ("One", "Two"):
        store.add_task(title, due=date.today())
    page = open_page(window, "steady")
    assert page.title.get_label() == "One" and "1 more" in page.note.get_label()
    press(page, "Not now")
    assert page.title.get_label() == "Two"
    press(page, "Not now")
    assert page.title.get_label() == "One"
    press(page, "Done")
    assert page.title.get_label() == "Two"
    page.thought.set_text("Buy milk")
    page.thought.emit("activate")
    assert [t["title"] for t in store.tasks()] == ["Two", "Buy milk"]
    press(page, "Focus for 15 minutes")
    assert window._pages.get_visible_child_name() == "focus"
    assert window._ends_at is not None


def test_study_courses_classes_and_exams(window, store):
    page = open_page(window, "study")
    press(page, "Add course…")
    fill(window.get_visible_dialog(), "Biology", "Dr Osei", "B12")
    press(window.get_visible_dialog(), "Add")
    (course,) = store.courses()
    press(page, "Add class…")
    press(window.get_visible_dialog(), "Add")
    (lesson,) = store.events(date.today(), date.today())
    assert (lesson["course_id"], lesson["weekly"], lesson["area"]) == (course["id"], 1, "study")
    assert f"{date.today():%A}" in words(page.timetable) and "B12" in words(page.timetable)
    press(page, "Add assignment…")
    fill(window.get_visible_dialog(), "Lab report")
    press(window.get_visible_dialog(), "Add")
    assert store.tasks()[0]["project"] == "Biology"
    assert "0 of 1 assignments done" in words(page.courses)
    press(page, "Add exam…")
    fill(window.get_visible_dialog(), "Midterm")
    press(window.get_visible_dialog(), "Add")
    assert "Days left: 0" in words(page.exams)


def test_goals_move_between_quarters(window, store):
    page = open_page(window, "goals")
    page.new.set_text("Run 5 km")
    page.new.emit("activate")
    now = page.quarter
    next(find(page.goals, Gtk.SpinButton)).set_value(40)
    assert store.goals(now)[0]["progress"] == 40
    press(page, "Next quarter")
    assert page.quarter != now and list(list_rows(page.goals)) == []


def test_check_in_saves_and_loads(window, store):
    page = open_page(window, "checkin")
    today = date.today()
    assert store.checkins(today, today) == []
    page.moods[4].set_active(True)
    page.sleep.set_selected(16)
    page.note.set_text("Good day")
    page.note.emit("activate")
    (saved,) = store.checkins(today, today)
    assert (saved["mood"], saved["sleep"], saved["note"]) == (4, 7.5, "Good day")
    again = pages.CheckInPage(window)
    again.refresh()
    assert again.moods[4].get_active() and again.note.get_text() == "Good day"
    assert store.checkins(today, today) == [saved]


def test_app_time_limits_and_switch(window, store, tmp_path):
    for _i in range(20):
        store.add_app_minute("firefox", date.today())
    page = open_page(window, "apps")
    assert "Today: 20 min" in words(page.apps)
    next(find(page.apps, Gtk.DropDown)).set_selected(1)
    pump(GLib)
    assert store.app_minutes(date.today(), date.today())[0]["limit"] == 15
    assert "Limit reached" in words(page.apps)
    page.enabled.set_active(False)
    assert json.loads((tmp_path / "context.json").read_text()) == {"track_app_time": False}


def test_how_much_of_the_year_is_over():
    assert dict(pages.elapsed(date(2026, 12, 31))) == {
        "Week": 57,
        "Month": 100,
        "Quarter": 100,
        "Year": 100,
    }
    assert dict(pages.elapsed(date(2027, 2, 14)))["Month"] == 50


def test_focus_counts_real_time_and_saves_on_close(store, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ui.time, "monotonic", lambda: clock[0])
    win = ui.TodayWindow(store=store)
    win._focus_area.set_selected(1)
    win._toggle_focus()
    clock[0] += 59
    win._toggle_focus()
    assert store.balance()[ui.AREAS[0]]["minutes"] == 0

    win._toggle_focus()
    clock[0] += 10 * 60 + 5
    win._tick()
    assert win._clock.get_label() == "14:55"
    win.realize()  # GTK ignores close() on a window that was never shown
    win.close()
    assert store.balance()[ui.AREAS[0]]["minutes"] == 10


def test_focus_never_saves_more_than_the_chosen_length(store, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(ui.time, "monotonic", lambda: clock[0])
    win = ui.TodayWindow(store=store)
    win._focus_area.set_selected(1)
    win._toggle_focus()
    clock[0] += 9000  # the computer slept
    assert win._tick() == GLib.SOURCE_REMOVE
    assert store.balance()[ui.AREAS[0]]["minutes"] == 25
    win.close()


def test_rating_an_area(window, store):
    entry = next(list_rows(window._balance))
    list(find(entry, Gtk.ToggleButton))[6].set_active(True)
    assert store.balance()[ui.AREAS[0]]["score"] == 7


# Colours ---------------------------------------------------------------------


def _light(rgb):
    parts = [c / 255 for c in rgb]
    parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def test_area_colours_are_readable_on_every_set():
    sheets = sorted((ROOT / "apps/shared/keycaps").glob("*.css"))
    sheets.append(ROOT / "apps/shared/axon-design-tokens-hc.css")
    assert len(sheets) > 20
    for sheet in sheets:
        found = re.findall(r"@define-color axon_(\w+) #(\w{6});", sheet.read_text())
        colour = {name: tuple(bytes.fromhex(value)) for name, value in found}

        def tint(key, colour=colour):
            return [b + (k - b) * 0.2 for b, k in zip(colour["bg"], colour[key], strict=True)]

        pairs = [(colour[f"key_{k}"], colour[f"key_{k}_fg"]) for k in ("extra", "mod", "accent")]
        pairs += [(tint("key_accent"), colour["fg"]), (tint("key_extra"), colour["fg"])]
        pairs.append((colour["surface_raised"], colour["fg"]))
        for ground, ink in pairs:
            low, high = sorted((_light(ground), _light(ink)))
            assert (high + 0.05) / (low + 0.05) >= 4.5, (sheet.name, ground, ink)
