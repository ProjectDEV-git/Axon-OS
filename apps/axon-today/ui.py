"""Axon Today window: tasks, the day's plan, habits, focus and balance."""

from __future__ import annotations

import sqlite3
import sys
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

from axon_gtk_utils import announce, fit_default_size, load_app_css
from gi.repository import Adw, GLib, Gtk, Pango
from life_store import AREAS, MAX_TEXT, LifeStore

try:
    from i18n import N_, _
except ImportError:

    def _(text: str) -> str:  # type: ignore[no-redef]
        return text

    N_ = _

HOUR = 44  # pixels per hour in the plan
PLAN_LEFT = 48
PLAN_WIDTH = 326
FOCUS_MINUTES = (15, 25, 50, 90)
AREA_NAMES = {
    "study": N_("Study"),
    "work": N_("Work"),
    "health": N_("Health"),
    "people": N_("People"),
    "play": N_("Play"),
    "rest": N_("Rest"),
}


# Pure helpers ---------------------------------------------------------------


def day_name(day: date, today: date) -> str:
    """Today, Tomorrow, Yesterday, a weekday within the week, or the date."""
    away = (day - today).days
    if away in (-1, 0, 1):
        return {-1: _("Yesterday"), 0: _("Today"), 1: _("Tomorrow")}[away]
    if 1 < away < 7:
        return day.strftime("%A")
    return day.strftime("%-d %B" if day.year == today.year else "%-d %B %Y")


def event_span(day: date, starts: int, ends: int) -> tuple[str, str]:
    """Store times for minutes of *day*; an end at or before the start is the next day."""
    midnight = datetime(day.year, day.month, day.day)
    if ends <= starts:
        ends += 24 * 60
    first, last = midnight + timedelta(minutes=starts), midnight + timedelta(minutes=ends)
    return first.isoformat(timespec="minutes"), last.isoformat(timespec="minutes")


def place_events(
    events: list[dict[str, Any]], day: date
) -> list[tuple[dict[str, Any], int, int, int, int]]:
    """Lay out one day as ``(event, first minute, last minute, column, columns)``.

    Events are cut at midnight, and events that overlap share the width. Short
    ones count as half an hour, so their names stay readable.
    """
    midnight = datetime(day.year, day.month, day.day)

    def minute(value: str) -> int:
        return int((datetime.fromisoformat(value) - midnight).total_seconds() // 60)

    placed: list[tuple[dict[str, Any], int, int, int, int]] = []
    group: list[tuple[dict[str, Any], int, int, int]] = []
    columns: list[int] = []  # where each column of the current group is free again

    def close_group() -> None:
        placed.extend((*item, len(columns)) for item in group)
        group.clear()
        columns.clear()

    for event in events:
        start = min(max(0, minute(event["starts"])), 24 * 60 - 30)
        end = min(24 * 60, max(minute(event["ends"]), start + 30))
        if columns and start >= max(columns):
            close_group()
        column = next((i for i, free in enumerate(columns) if free <= start), len(columns))
        if column == len(columns):
            columns.append(end)
        else:
            columns[column] = end
        group.append((event, start, end, column))
    close_group()
    return placed


# Small widgets --------------------------------------------------------------


def text(value: str, *classes: str, **props: Any) -> Gtk.Label:
    """A left-aligned label."""
    return Gtk.Label(label=value, xalign=0, css_classes=list(classes), **props)


def box(*children: Gtk.Widget, across: bool = False, gap: int = 0, **props: Any) -> Gtk.Box:
    """A box holding *children*."""
    way = Gtk.Orientation.HORIZONTAL if across else Gtk.Orientation.VERTICAL
    made = Gtk.Box(orientation=way, spacing=gap, **props)
    for child in children:
        made.append(child)
    return made


def button(label: str, action: Callable[[], Any], *classes: str, **props: Any) -> Gtk.Button:
    """A text button that calls *action*."""
    made = Gtk.Button(label=label, css_classes=list(classes), **props)
    made.connect("clicked", lambda _b: action())
    return made


def icon_button(icon: str, name: str, action: Callable[[], Any], **props: Any) -> Gtk.Button:
    """A flat icon button with a name for screen readers."""
    made = Gtk.Button(
        icon_name=icon, tooltip_text=name, css_classes=["flat"], valign=Gtk.Align.CENTER, **props
    )
    set_name(made, name)
    made.connect("clicked", lambda _b: action())
    return made


def set_name(widget: Gtk.Widget, name: str) -> None:
    """Set the name screen readers use for *widget*."""
    widget.update_property([Gtk.AccessibleProperty.LABEL], [name])


def scroller(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    """Scroll *child* up and down only."""
    return Gtk.ScrolledWindow(child=child, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)


def rows(empty: str) -> Gtk.ListBox:
    """A plain list that shows *empty* when it has no rows."""
    made = Gtk.ListBox(css_classes=["rows"], selection_mode=Gtk.SelectionMode.NONE)
    made.set_placeholder(text(empty, "dim-label", wrap=True, margin_top=12))
    return made


def row(*children: Gtk.Widget) -> Gtk.ListBoxRow:
    """A row whose controls take the focus, not the row itself."""
    return Gtk.ListBoxRow(
        child=box(*children, across=True, gap=10), activatable=False, focusable=False
    )


def area_choice() -> Gtk.DropDown:
    """A menu of life areas; the first entry means none."""
    made = Gtk.DropDown.new_from_strings([_("No area"), *(_(AREA_NAMES[a]) for a in AREAS)])
    made.set_tooltip_text(_("Area"))
    set_name(made, _("Area"))
    return made


def chosen_area(choice: Gtk.DropDown) -> str:
    """The area picked in :func:`area_choice`, or an empty string."""
    index = choice.get_selected()
    return AREAS[index - 1] if index else ""


class DateButton(Gtk.MenuButton):
    """Shows a day and opens a calendar to change it. ``day`` may be None."""

    def __init__(self, day: date | None, none_label: str = "") -> None:
        super().__init__()
        self._none = none_label
        self.changed: Callable[[], None] | None = None
        self._calendar = Gtk.Calendar()
        self._calendar.connect("day-selected", self._on_picked)
        inside = box(self._calendar, gap=8)
        if none_label:
            inside.append(button(none_label, lambda: self._finish(None)))
        self.set_popover(Gtk.Popover(child=inside))
        self.set_day(day)

    def set_day(self, day: date | None) -> None:
        """Show *day* without calling ``changed``."""
        self.day = day
        self.set_label(day_name(day, date.today()) if day else self._none)
        if day:
            self._calendar.handler_block_by_func(self._on_picked)
            self._calendar.select_day(
                GLib.DateTime.new_local(day.year, day.month, day.day, 0, 0, 0)
            )
            self._calendar.handler_unblock_by_func(self._on_picked)

    def _on_picked(self, calendar: Gtk.Calendar) -> None:
        self._finish(date(*calendar.get_date().get_ymd()))

    def _finish(self, day: date | None) -> None:
        self.set_day(day)
        self.popdown()
        if self.changed:
            self.changed()


# Window ---------------------------------------------------------------------


class TodayWindow(Adw.ApplicationWindow):
    """The Today app. All data lives in :class:`LifeStore`, on this computer."""

    def __init__(self, app: Adw.Application | None = None, store: LifeStore | None = None) -> None:
        super().__init__(application=app)
        load_app_css(Path(__file__).parent / "main.css")
        self.set_title(_("Today"))
        fit_default_size(self, 980, 680)
        self._toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView(content=self._toasts, css_classes=["today"])
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)
        try:
            self.store = store or LifeStore()
        except (OSError, sqlite3.Error) as error:
            self._toasts.set_child(
                Adw.StatusPage(
                    icon_name="dialog-warning-symbolic",
                    title=_("Your tasks could not be opened"),
                    description=GLib.markup_escape_text(str(error)),
                )
            )
            return

        self._today = date.today()
        self._shown = self._today
        self._now_line: Gtk.Box | None = None
        self._ends_at: float | None = None  # monotonic time the focus timer runs out
        self._minutes = FOCUS_MINUTES[1]
        self._pages = Gtk.Stack(hexpand=True)
        side = Gtk.ListBox(css_classes=["side"], width_request=150)
        for key, name, page in (
            ("today", _("Today"), self._today_page()),
            ("habits", _("Habits"), self._habits_page()),
            ("focus", _("Focus"), self._focus_page()),
            ("balance", _("Balance"), self._balance_page()),
        ):
            self._pages.add_named(page, key)
            entry = Gtk.ListBoxRow(child=text(name), name=key)
            side.append(entry)
        side.connect("row-selected", self._on_page)
        side.select_row(side.get_row_at_index(0))
        self._side = side
        self._toasts.set_child(box(side, self._pages, across=True))

        self.refresh()
        GLib.idle_add(self._scroll_to_now)
        self._minute_id = GLib.timeout_add_seconds(30, self._on_minute)
        # Other parts of Axon can change the same data while this window is behind.
        self.connect("notify::is-active", lambda *_a: self.is_active() and self.refresh())
        self.connect("close-request", self._on_close)

    # Shared -----------------------------------------------------------------

    def refresh(self) -> None:
        """Reload every page from the store."""
        self._try(self._fill_tasks)
        self._try(self._fill_plan)
        self._try(self._fill_habits)
        self._try(self._fill_balance)

    def _try(self, action: Callable[[], Any]) -> bool:
        """Run a store action; show the problem instead of losing it."""
        try:
            action()
        except (ValueError, OSError, sqlite3.Error) as error:
            message = _("That did not work: {error}").format(error=error)
            self._toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(message)))
            announce(self, message, important=True)
            return False
        return True

    def _ask_delete(self, title: str, body: str, action: Callable[[], Any]) -> None:
        dialog = Adw.AlertDialog(heading=title, body=body)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "delete" and self._try(action):
                self.refresh()

        dialog.connect("response", answered)
        dialog.present(self)

    def _on_page(self, _side: Gtk.ListBox, picked: Gtk.ListBoxRow | None) -> None:
        if picked:
            self._pages.set_visible_child_name(picked.get_name())

    def _on_minute(self) -> bool:
        if date.today() != self._today:
            follow = self._shown == self._today
            self._today = date.today()
            if follow:
                self._shown = self._today
            self.refresh()
        elif self._now_line:
            # Move the line only: a rebuild would take the focus off an event.
            self._plan.move(self._now_line, PLAN_LEFT - 8, self._now_y())
        return GLib.SOURCE_CONTINUE

    def _on_close(self, _window: Gtk.Window) -> bool:
        self._stop_focus()
        GLib.source_remove(self._minute_id)
        return False

    # Today: tasks -----------------------------------------------------------

    def _today_page(self) -> Gtk.Widget:
        self._finished = Gtk.ToggleButton(label=_("Finished"), css_classes=["flat"])
        self._finished.connect("toggled", lambda _b: self._try(self._fill_tasks))
        self._tasks = rows(_("Nothing here. Add a task below."))
        self._task_entry = Gtk.Entry(
            placeholder_text=_("Add a task"), max_length=MAX_TEXT, hexpand=True
        )
        set_name(self._task_entry, _("New task"))
        self._task_entry.connect("activate", lambda _e: self._add_task())
        self._task_due = DateButton(self._today, _("No date"))
        self._task_due.set_tooltip_text(_("Due"))
        self._task_area = area_choice()
        tasks = box(
            box(text(_("To do"), "title-4", hexpand=True), self._finished, across=True),
            scroller(self._tasks),
            self._task_entry,
            box(
                self._task_due,
                self._task_area,
                box(hexpand=True),
                button(_("Add task"), self._add_task, "suggested-action"),
                across=True,
                gap=8,
            ),
            gap=8,
            hexpand=True,
        )

        self._plan_title = text("", "title-4", hexpand=True)
        self._plan = Gtk.Fixed(height_request=24 * HOUR + 12, width_request=PLAN_LEFT + PLAN_WIDTH)
        self._plan_scroll = scroller(self._plan)
        plan = box(
            box(
                self._plan_title,
                icon_button("go-previous-symbolic", _("Previous day"), lambda: self._show_day(-1)),
                button(_("Today"), lambda: self._show_day(0), "flat"),
                icon_button("go-next-symbolic", _("Next day"), lambda: self._show_day(1)),
                across=True,
            ),
            self._plan_scroll,
            button(_("Add event…"), self._event_dialog, halign=Gtk.Align.END),
            gap=8,
            width_request=PLAN_LEFT + PLAN_WIDTH + 14,
        )
        return box(
            tasks,
            plan,
            across=True,
            gap=22,
            margin_top=14,
            margin_bottom=16,
            margin_start=18,
            margin_end=18,
        )

    def _add_task(self) -> None:
        title = self._task_entry.get_text().strip()
        if not title:
            self._task_entry.grab_focus()
            return
        due = self._task_due.day.isoformat() if self._task_due.day else None
        area = chosen_area(self._task_area)
        if self._try(lambda: self.store.add_task(title, due=due, area=area)):
            self._task_entry.set_text("")
            self._finished.set_active(False)
            self._try(self._fill_tasks)

    def _fill_tasks(self) -> None:
        finished = self._finished.get_active()
        found = self.store.tasks(done=finished)
        self._tasks.remove_all()
        for task in found:
            self._tasks.append(self._task_row(task, finished))

    def _task_row(self, task: dict[str, Any], finished: bool) -> Gtk.ListBoxRow:
        title = text(task["title"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        due = date.fromisoformat(task["due"]) if task["due"] else None
        late = bool(due and due < self._today and not finished)
        when = day_name(due, self._today) if due else _("No date")
        if late:
            when = _("Late: {day}").format(day=when)
        note = " · ".join(filter(None, (when, task["project"])))
        check = Gtk.CheckButton(active=finished, valign=Gtk.Align.CENTER)
        set_name(check, _("Done: {title}").format(title=task["title"]))

        def toggled(_check: Gtk.CheckButton) -> None:
            done = check.get_active()
            if self._try(lambda: self.store.set_task_done(task["id"], done)):
                (title.add_css_class if done else title.remove_css_class)("done")

        if finished:
            title.add_css_class("done")
        check.connect("toggled", toggled)
        made = [
            check,
            box(title, text(note, "small", "late" if late else "dim-label"), hexpand=True),
        ]
        if task["area"]:
            made.append(
                text(
                    _(AREA_NAMES[task["area"]]),
                    "chip",
                    f"area-{task['area']}",
                    valign=Gtk.Align.CENTER,
                )
            )
        made.append(
            icon_button(
                "user-trash-symbolic",
                _("Delete {title}").format(title=task["title"]),
                lambda: self._ask_delete(
                    _("Delete this task?"),
                    task["title"],
                    lambda: self.store.delete_task(task["id"]),
                ),
            )
        )
        return row(*made)

    # Today: plan ------------------------------------------------------------

    def _show_day(self, step: int) -> None:
        self._shown = self._shown + timedelta(days=step) if step else self._today
        self._try(self._fill_plan)

    def _scroll_to_now(self) -> bool:
        hour = max(0, datetime.now().hour - 1)
        self._plan_scroll.get_vadjustment().set_value(hour * HOUR)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _now_y() -> float:
        now = datetime.now()
        return (now.hour * 60 + now.minute) * HOUR / 60 + 8

    def _fill_plan(self) -> None:
        found = self.store.events(self._shown, self._shown)
        self._plan_title.set_label(self._shown.strftime("%A %-d %B"))
        while child := self._plan.get_first_child():
            self._plan.remove(child)
        for hour in range(24):
            self._plan.put(text(f"{hour:02}:00", "small", "dim-label", "numeric"), 0, hour * HOUR)
            line = Gtk.Separator()
            line.set_size_request(PLAN_WIDTH, 1)
            self._plan.put(line, PLAN_LEFT, hour * HOUR + 8)
        self._now_line = None
        if self._shown == self._today:
            self._now_line = box(css_classes=["now"])
            self._now_line.set_size_request(PLAN_WIDTH + 8, 2)
            self._plan.put(self._now_line, PLAN_LEFT - 8, self._now_y())
        for event, start, end, column, columns in place_events(found, self._shown):
            width = PLAN_WIDTH // columns
            block = self._event_block(event, (end - start) * HOUR // 60)
            block.set_size_request(width - 2, (end - start) * HOUR // 60 - 2)
            self._plan.put(block, PLAN_LEFT + column * width, start * HOUR / 60 + 9)

    def _event_block(self, event: dict[str, Any], height: int) -> Gtk.Button:
        starts, ends = (datetime.fromisoformat(event[key]) for key in ("starts", "ends"))
        area = _(AREA_NAMES[event["area"]]) if event["area"] else ""
        detail = " · ".join(filter(None, (f"{starts:%H:%M} – {ends:%H:%M}", area)))
        label = box(
            text(
                event["title"], ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True
            ),
            valign=Gtk.Align.START if height > HOUR // 2 else Gtk.Align.CENTER,
        )
        if height >= HOUR:
            label.append(
                text(detail, "small", ellipsize=Pango.EllipsizeMode.END, max_width_chars=1)
            )
        block = Gtk.Button(
            child=label,
            tooltip_text=f"{event['title']}\n{detail}",
            css_classes=["event", f"area-{event['area'] or 'none'}"],
        )
        set_name(block, f"{event['title']}, {detail}")
        repeats = _("Every repeat of this event is deleted too.") if event["weekly"] else ""
        block.connect(
            "clicked",
            lambda _b: self._ask_delete(
                _("Delete this event?"),
                "\n".join(filter(None, (event["title"], detail, repeats))),
                lambda: self.store.delete_event(event["id"]),
            ),
        )
        return block

    def _event_dialog(self) -> Adw.Dialog:
        title = Gtk.Entry(placeholder_text=_("What is it?"), max_length=MAX_TEXT)
        set_name(title, _("Event name"))
        day = DateButton(self._shown)
        times = [f"{m // 60:02}:{m % 60:02}" for m in range(0, 24 * 60, 15)]
        starts, ends = (Gtk.DropDown.new_from_strings(times) for _i in range(2))
        first = min(datetime.now().hour + 1, 23) * 4
        starts.set_selected(first)
        ends.set_selected((first + 4) % 96)
        set_name(starts, _("Starts"))
        set_name(ends, _("Ends"))
        overnight = text(_("Ends the next day"), "small", "dim-label")
        area = area_choice()
        weekly = Gtk.CheckButton(label=_("Every week"))
        until = DateButton(None, _("No end date"))
        last = box(text(_("Until")), until, across=True, gap=8)
        weekly.bind_property("active", last, "visible", 2)  # SYNC_CREATE

        def times_changed(*_a: Any) -> None:
            overnight.set_visible(ends.get_selected() <= starts.get_selected())

        def start_moved(*_a: Any) -> None:
            ends.set_selected((starts.get_selected() + 4) % 96)
            times_changed()

        starts.connect("notify::selected", start_moved)
        ends.connect("notify::selected", times_changed)
        times_changed()
        dialog = Adw.Dialog(title=_("New event"), content_width=380)

        def save(*_a: Any) -> None:
            name = title.get_text().strip()
            if not name:
                title.grab_focus()
                return
            span = event_span(day.day, starts.get_selected() * 15, ends.get_selected() * 15)
            repeat = weekly.get_active()
            stop = until.day.isoformat() if repeat and until.day else None
            if self._try(
                lambda: self.store.add_event(
                    name, *span, weekly=repeat, until=stop, area=chosen_area(area)
                )
            ):
                self._shown = day.day
                self._try(self._fill_plan)
                dialog.close()

        title.connect("activate", save)
        bar = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        bar.pack_start(button(_("Cancel"), dialog.close))
        bar.pack_end(button(_("Add"), save, "suggested-action"))
        view = Adw.ToolbarView(
            content=box(
                title,
                box(day, area, across=True, gap=8),
                box(starts, text("–"), ends, overnight, across=True, gap=8),
                weekly,
                last,
                gap=12,
                margin_top=8,
                margin_bottom=18,
                margin_start=18,
                margin_end=18,
            )
        )
        view.add_top_bar(bar)
        dialog.set_child(view)
        dialog.set_focus(title)
        dialog.present(self)
        return dialog

    # Habits -----------------------------------------------------------------

    def _habits_page(self) -> Gtk.Widget:
        self._habits = rows(_("No habits yet. Add one below."))
        self._habit_entry = Gtk.Entry(
            placeholder_text=_("Add a habit"), max_length=MAX_TEXT, hexpand=True
        )
        set_name(self._habit_entry, _("New habit"))
        self._habit_entry.connect("activate", lambda _e: self._add_habit())
        self._habit_goal = Gtk.DropDown.new_from_strings(
            [
                _("Every day"),
                *(_("{n} days a week").format(n=n) for n in range(6, 1, -1)),
                _("Once a week"),
            ]
        )
        set_name(self._habit_goal, _("Goal"))
        return self._page(
            _("Habits this week"),
            scroller(self._habits),
            box(
                self._habit_entry,
                self._habit_goal,
                button(_("Add habit"), self._add_habit, "suggested-action"),
                across=True,
                gap=8,
            ),
        )

    def _page(self, title: str, *children: Gtk.Widget) -> Gtk.Box:
        return box(
            text(title, "title-4"),
            *children,
            gap=10,
            margin_top=14,
            margin_bottom=16,
            margin_start=18,
            margin_end=18,
        )

    def _add_habit(self) -> None:
        name = self._habit_entry.get_text().strip()
        if not name:
            self._habit_entry.grab_focus()
            return
        goal = 7 - self._habit_goal.get_selected()
        if self._try(lambda: self.store.add_habit(name, per_week=goal)):
            self._habit_entry.set_text("")
            self._try(self._fill_habits)

    @staticmethod
    def _habit_note(habit: dict[str, Any]) -> str:
        daily = habit["per_week"] == 7
        goal = _("Every day") if daily else _("Goal: {n} a week").format(n=habit["per_week"])
        if not habit["streak"]:
            return goal
        streak = _("days in a row: {n}") if daily else _("weeks in a row: {n}")
        return f"{goal} · {streak.format(n=habit['streak'])}"

    def _fill_habits(self) -> None:
        found = self.store.habits(self._today)
        self._habits.remove_all()
        monday = self._today - timedelta(days=self._today.weekday())
        for habit in found:
            note = text(self._habit_note(habit), "small", "dim-label")
            made: list[Gtk.Widget] = [
                box(
                    text(habit["name"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR),
                    note,
                    hexpand=True,
                )
            ]
            for offset in range(7):
                day = monday + timedelta(days=offset)
                key = Gtk.ToggleButton(
                    label=day.strftime("%a")[:2],
                    active=day.isoformat() in habit["this_week"],
                    sensitive=day <= self._today,
                    css_classes=["day"],
                    valign=Gtk.Align.CENTER,
                )
                set_name(key, f"{habit['name']}, {day:%A}")
                key.connect("toggled", self._on_habit_day, habit["id"], day, note)
                made.append(key)
            made.append(
                icon_button(
                    "user-trash-symbolic",
                    _("Delete {title}").format(title=habit["name"]),
                    lambda habit=habit: self._ask_delete(
                        _("Delete this habit?"),
                        _("“{name}” and its history are deleted.").format(name=habit["name"]),
                        lambda: self.store.delete_habit(habit["id"]),
                    ),
                )
            )
            self._habits.append(row(*made))

    def _on_habit_day(
        self, key: Gtk.ToggleButton, habit_id: int, day: date, note: Gtk.Label
    ) -> None:
        done = key.get_active()
        if not self._try(lambda: self.store.set_habit(habit_id, day, done)):
            return
        # Only the note changes, so the pressed key keeps the keyboard focus.
        for habit in self.store.habits(self._today):
            if habit["id"] == habit_id:
                note.set_label(self._habit_note(habit))

    # Focus ------------------------------------------------------------------

    def _focus_page(self) -> Gtk.Widget:
        self._clock = Gtk.Label(css_classes=["timer"])
        self._length = Gtk.DropDown.new_from_strings(
            [_("{n} minutes").format(n=n) for n in FOCUS_MINUTES]
        )
        self._length.set_selected(1)
        set_name(self._length, _("Length"))
        self._length.connect("notify::selected", lambda *_a: self._show_clock())
        self._focus_area = area_choice()
        self._focus_button = button(_("Start focus"), self._toggle_focus, "suggested-action")
        self._show_clock()
        return self._page(
            _("Focus"),
            box(
                self._clock,
                box(self._length, self._focus_area, across=True, gap=8, halign=Gtk.Align.CENTER),
                self._focus_button,
                gap=16,
                vexpand=True,
                valign=Gtk.Align.CENTER,
                halign=Gtk.Align.CENTER,
            ),
        )

    def _show_clock(self) -> None:
        left = FOCUS_MINUTES[self._length.get_selected()] * 60
        if self._ends_at is not None:
            left = max(0, round(self._ends_at - time.monotonic()))
        self._clock.set_label(f"{left // 60:02}:{left % 60:02}")

    def _toggle_focus(self) -> None:
        if self._ends_at is not None:
            self._stop_focus()
            return
        self._minutes = FOCUS_MINUTES[self._length.get_selected()]
        self._ends_at = time.monotonic() + self._minutes * 60
        self._length.set_sensitive(False)
        self._focus_area.set_sensitive(False)
        self._focus_button.set_label(_("Stop and save"))
        self._tick_id = GLib.timeout_add_seconds(1, self._tick)

    def _tick(self) -> bool:
        self._show_clock()
        if self._ends_at is not None and time.monotonic() < self._ends_at:
            return GLib.SOURCE_CONTINUE
        self._tick_id = 0
        self._stop_focus()
        return GLib.SOURCE_REMOVE

    def _stop_focus(self) -> None:
        if self._ends_at is None:
            return
        if self._tick_id:
            GLib.source_remove(self._tick_id)
        left = max(0.0, self._ends_at - time.monotonic())
        self._ends_at = None
        self._length.set_sensitive(True)
        self._focus_area.set_sensitive(True)
        self._focus_button.set_label(_("Start focus"))
        self._show_clock()
        spent = int(self._minutes - left / 60)
        if not spent:
            return
        area = chosen_area(self._focus_area)
        if self._try(lambda: self.store.log_focus(spent, area)):
            message = _("Focus saved: {n} min").format(n=spent)
            self._toasts.add_toast(Adw.Toast(title=message))
            announce(self, message)
            self._try(self._fill_balance)

    # Balance ----------------------------------------------------------------

    def _balance_page(self) -> Gtk.Widget:
        self._balance = rows("")
        return self._page(
            _("Balance"),
            text(
                _("How is each part of life going? 1 is poor, 10 is great."),
                "dim-label",
                wrap=True,
            ),
            scroller(self._balance),
        )

    def _fill_balance(self) -> None:
        found = self.store.balance(self._today)
        self._balance.remove_all()
        for area, now in found.items():
            name = _(AREA_NAMES[area])
            keys = box(across=True, gap=4, valign=Gtk.Align.CENTER)
            first = None
            for score in range(1, 11):
                key = Gtk.ToggleButton(
                    label=str(score), active=score == now["score"], css_classes=["day"], group=first
                )
                first = first or key
                set_name(key, _("{area}: {score} of 10").format(area=name, score=score))
                key.connect("toggled", self._on_rated, area, score)
                keys.append(key)
            minutes = _("Focus this week: {n} min").format(n=now["minutes"])
            self._balance.append(
                row(box(text(name), text(minutes, "small", "dim-label"), hexpand=True), keys)
            )

    def _on_rated(self, key: Gtk.ToggleButton, area: str, score: int) -> None:
        if key.get_active():
            self._try(lambda: self.store.rate_area(area, score))
