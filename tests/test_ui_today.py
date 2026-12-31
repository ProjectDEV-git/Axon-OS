"""Today window: tasks, day plan, habits, focus timer and balance."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from tests.gtk_helpers import ROOT, load_module, pump, require_gtk

Gtk, Adw, GLib = require_gtk()

ui = load_module("axon_today_ui", "apps/axon-today/ui.py")

DAY = date(2026, 3, 4)


def event(starts, ends, title="x"):
    return {"title": title, "starts": starts, "ends": ends}


def layout(*events):
    return [item[1:] for item in ui.place_events(list(events), DAY)]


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

    next(find(entry, Gtk.Button)).emit("clicked")
    pump(GLib)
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
    dialog = window._event_dialog()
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
