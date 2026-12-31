"""Axon Today window: tasks, the day's plan, habits, focus and balance."""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

_here = Path(__file__).resolve().parent
sys.path[:0] = [str(_here), str(_here.parent / "shared")]

from account_events import account_events
from axon_gtk_utils import announce, fit_default_size, load_app_css
from gi.repository import Adw, GLib, GObject, Gtk, Pango
from life_store import AREAS, LifeStore, period_start
from today_pages import (
    AppTimePage,
    CheckInPage,
    GoalsPage,
    Page,
    SteadyPage,
    StudyPage,
    month_summary,
)
from today_widgets import (
    AREA_NAMES,
    PRIORITY_NAMES,
    DateButton,
    _,
    area_chip,
    area_choice,
    box,
    button,
    choice,
    chosen_area,
    day_name,
    entry,
    form,
    icon_button,
    meter,
    page_box,
    priority_choice,
    row,
    rows,
    scroller,
    set_name,
    text,
    time_choice,
)

HOUR = 44  # pixels per hour in the plan
PLAN_LEFT = 48
PLAN_WIDTH = 326
FOCUS_MINUTES = (15, 25, 50, 90)
HABIT_TARGETS = (
    *(("week", n) for n in range(7, 0, -1)),
    ("month", 4),
    ("month", 2),
    ("month", 1),
    ("year", 4),
    ("year", 1),
)
EXAM_NOTICE_DAYS = 14
ACCOUNTS_FRESH_SECONDS = 60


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
        self._closed = False
        self._accounts: dict[date, tuple[float, list[dict[str, Any]]]] = {}
        self._reading: set[date] = set()
        self._pages = Gtk.Stack(hexpand=True)
        self._later = {
            "steady": SteadyPage,
            "study": StudyPage,
            "goals": GoalsPage,
            "checkin": CheckInPage,
            "apps": AppTimePage,
        }
        side = Gtk.ListBox(css_classes=["side"], width_request=150)
        for key, name, page in (
            ("today", _("Today"), self._today_page()),
            ("steady", _("Steady"), None),
            ("study", _("Study"), None),
            ("goals", _("Goals"), None),
            ("habits", _("Habits"), self._habits_page()),
            ("checkin", _("Check-in"), None),
            ("focus", _("Focus"), self._focus_page()),
            ("balance", _("Balance"), self._balance_page()),
            ("apps", _("Time in apps"), None),
        ):
            if page:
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

    @property
    def today(self) -> date:
        """The day shown as today; it moves on at midnight."""
        return self._today

    def refresh(self) -> None:
        """Reload every page from the store."""
        self.attempt(self._fill_tasks)
        self.attempt(self._fill_plan)
        self.attempt(self._fill_habits)
        self.attempt(self._fill_balance)
        shown = self._pages.get_visible_child()
        if isinstance(shown, Page):
            self.attempt(shown.refresh)

    def say(self, message: str) -> None:
        """Show a short message and have screen readers read it."""
        self._toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(message)))
        announce(self, message)

    def attempt(self, action: Callable[[], Any]) -> bool:
        """Run a store action; show the problem instead of losing it."""
        try:
            action()
        except (ValueError, OSError, sqlite3.Error) as error:
            message = _("That did not work: {error}").format(error=error)
            self._toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(message)))
            announce(self, message, important=True)
            return False
        return True

    def ask_delete(self, title: str, body: str, action: Callable[[], Any]) -> None:
        dialog = Adw.AlertDialog(heading=title, body=body)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "delete" and self.attempt(action):
                self.refresh()

        dialog.connect("response", answered)
        dialog.present(self)

    def _on_page(self, _side: Gtk.ListBox, picked: Gtk.ListBoxRow | None) -> None:
        if not picked:
            return
        name = picked.get_name()
        if name in self._later:
            self._pages.add_named(self._later.pop(name)(self), name)
        self._pages.set_visible_child_name(name)
        page = self._pages.get_visible_child()
        if isinstance(page, Page):
            self.attempt(page.refresh)

    def open_page(self, name: str) -> None:
        """Select a page in the sidebar."""
        index = 0
        while found := self._side.get_row_at_index(index):
            if found.get_name() == name:
                self._side.select_row(found)
                return
            index += 1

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
        self._closed = True
        GLib.source_remove(self._minute_id)
        return False

    # Today: tasks -----------------------------------------------------------

    def _today_page(self) -> Gtk.Widget:
        self._finished = Gtk.ToggleButton(label=_("Finished"), css_classes=["flat"])
        self._finished.connect("toggled", lambda _b: self.attempt(self._fill_tasks))
        self._tasks = rows(_("Nothing here. Add a task below."))
        self._task_entry = entry(_("Add a task"), hexpand=True)
        self._task_entry.connect("activate", lambda _e: self._add_task())
        self._task_due = DateButton(self._today, _("No date"))
        self._task_due.set_tooltip_text(_("Due"))
        self._task_area = area_choice()
        self._task_priority = priority_choice()
        self._task_project = entry(_("Course or project"), hexpand=True)
        self._task_project.connect("activate", lambda _e: self._add_task())
        self._exam_note = text("", "chip", "area-study", wrap=True, visible=False)
        tasks = box(
            box(text(_("To do"), "title-4", hexpand=True), self._finished, across=True),
            self._exam_note,
            scroller(self._tasks),
            self._task_entry,
            box(self._task_project, self._task_priority, across=True, gap=8),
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

        self._all_day = text("", "small", wrap=True, visible=False)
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
            self._all_day,
            self._plan_scroll,
            button(_("Add event…"), self.event_dialog, halign=Gtk.Align.END),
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
        details = {
            "area": chosen_area(self._task_area),
            "priority": self._task_priority.get_selected() + 1,
            "project": self._task_project.get_text(),
        }
        if self.attempt(lambda: self.store.add_task(title, due=due, **details)):
            self._task_entry.set_text("")
            self._task_priority.set_selected(1)
            self._finished.set_active(False)
            self.attempt(self._fill_tasks)

    def task_dialog(
        self,
        task: dict[str, Any] | None = None,
        project: str = "",
        done: Callable[[], None] | None = None,
    ) -> Adw.Dialog:
        """Edit *task*, or add an assignment for the course *project*. *done* runs once saved."""
        old = task or {"title": "", "due": None, "priority": 2, "project": project, "area": "study"}
        title = entry(_("What is it?"), old["title"])
        due = DateButton(date.fromisoformat(old["due"]) if old["due"] else None, _("No date"))
        due.set_tooltip_text(_("Due"))
        priority, area = priority_choice(old["priority"]), area_choice(old["area"])
        where = entry(_("Course or project"), old["project"])

        def save() -> bool:
            fields = {
                "title": title.get_text(),
                "due": due.day,
                "priority": priority.get_selected() + 1,
                "project": where.get_text(),
                "area": chosen_area(area),
            }
            saved = self.attempt(
                lambda: self.store.update_task(task["id"], **fields)
                if task
                else self.store.add_task(**fields)
            )
            if saved:
                self.attempt(self._fill_tasks)
                if done:
                    self.attempt(done)
            return saved

        return form(
            self,
            _("Edit task") if task else _("New assignment"),
            _("Save") if task else _("Add"),
            save,
            title,
            box(due, priority, area, across=True, gap=8),
            where,
        )

    def _fill_exam_note(self) -> None:
        coming = next(iter(self.store.exams(self._today)), None)
        starts = datetime.fromisoformat(coming["starts"]) if coming else None
        near = bool(starts and 0 <= (starts.date() - self._today).days <= EXAM_NOTICE_DAYS)
        self._exam_note.set_visible(near)
        if near:
            when = f"{day_name(starts.date(), self._today)}, {starts:%H:%M}"
            self._exam_note.set_label(
                _("Next exam: {title}, {when}").format(title=coming["title"], when=when)
            )

    def _fill_tasks(self) -> None:
        self._fill_exam_note()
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
        priority = _(PRIORITY_NAMES[task["priority"] - 1]) if task["priority"] != 2 else ""
        note = " · ".join(filter(None, (when, priority, task["project"])))
        check = Gtk.CheckButton(active=finished, valign=Gtk.Align.CENTER)
        set_name(check, _("Done: {title}").format(title=task["title"]))

        def toggled(_check: Gtk.CheckButton) -> None:
            done = check.get_active()
            if self.attempt(lambda: self.store.set_task_done(task["id"], done)):
                (title.add_css_class if done else title.remove_css_class)("done")

        if finished:
            title.add_css_class("done")
        check.connect("toggled", toggled)
        made = [
            check,
            box(title, text(note, "small", "late" if late else "dim-label"), hexpand=True),
        ]
        if task["area"]:
            made.append(area_chip(task["area"]))
        made.append(
            icon_button(
                "document-edit-symbolic",
                _("Edit {title}").format(title=task["title"]),
                lambda: self.task_dialog(task),
            )
        )
        made.append(
            icon_button(
                "user-trash-symbolic",
                _("Delete {title}").format(title=task["title"]),
                lambda: self.ask_delete(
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
        self.attempt(self._fill_plan)

    def _scroll_to_now(self) -> bool:
        hour = max(0, datetime.now().hour - 1)
        self._plan_scroll.get_vadjustment().set_value(hour * HOUR)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _now_y() -> float:
        now = datetime.now()
        return (now.hour * 60 + now.minute) * HOUR / 60 + 8

    def _read_accounts(self, day: date) -> list[dict[str, Any]]:
        """Events of *day* from GNOME accounts as last read; reads them again if that is old."""
        read_at, found = self._accounts.get(day, (float("-inf"), []))
        if day not in self._reading and time.monotonic() - read_at > ACCOUNTS_FRESH_SECONDS:
            self._reading.add(day)

            def work() -> None:
                try:
                    events = account_events(day, day)
                except Exception:
                    events = []
                GLib.idle_add(self._accounts_read, day, events)

            threading.Thread(target=work, daemon=True).start()
        return found

    def _accounts_read(self, day: date, events: list[dict[str, Any]]) -> bool:
        self._reading.discard(day)
        changed = self._accounts.get(day, (0.0, []))[1] != events
        self._accounts[day] = (time.monotonic(), events)
        if changed and not self._closed and day == self._shown:
            self.attempt(self._fill_plan)
        return GLib.SOURCE_REMOVE

    def _fill_plan(self) -> None:
        accounts = self._read_accounts(self._shown)
        whole = [event["title"] for event in accounts if event["all_day"]]
        self._all_day.set_visible(bool(whole))
        self._all_day.set_label(_("All day: {events}").format(events=", ".join(whole)))
        found = self.store.events(self._shown, self._shown)
        found += [event for event in accounts if not event["all_day"]]
        found.sort(key=lambda event: event["starts"])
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

    def _event_block(self, event: dict[str, Any], height: int) -> Gtk.Widget:
        starts, ends = (datetime.fromisoformat(event[key]) for key in ("starts", "ends"))
        area = _(AREA_NAMES[event["area"]]) if event["area"] else event.get("calendar", "")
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
        look = {
            "tooltip_text": f"{event['title']}\n{detail}",
            "css_classes": ["event", f"area-{event['area'] or 'none'}"],
        }
        if "calendar" in event:
            block = box(label, **look)
            set_name(block, f"{event['title']}, {detail}")
            return block
        block = Gtk.Button(child=label, **look)
        set_name(block, f"{event['title']}, {detail}")
        repeats = _("Every repeat of this event is deleted too.") if event["weekly"] else ""
        block.connect(
            "clicked",
            lambda _b: self.ask_delete(
                _("Delete this event?"),
                "\n".join(filter(None, (event["title"], detail, repeats))),
                lambda: self.store.delete_event(event["id"]),
            ),
        )
        return block

    def event_dialog(
        self, course: dict[str, Any] | None = None, done: Callable[[], None] | None = None
    ) -> Adw.Dialog:
        """Ask for an event, or for a weekly class of *course*. *done* runs once saved."""
        title = entry(_("What is it?"), course["name"] if course else "")
        day = DateButton(self._shown)
        first = min(datetime.now().hour + 1, 23) * 4
        starts, ends = time_choice(_("Starts"), first), time_choice(_("Ends"), (first + 4) % 96)
        overnight = text(_("Ends the next day"), "small", "dim-label")
        area = area_choice("study" if course else "")
        weekly = Gtk.CheckButton(label=_("Every week"), active=bool(course))
        until = DateButton(None, _("No end date"))
        last = box(text(_("Until")), until, across=True, gap=8)
        weekly.bind_property("active", last, "visible", GObject.BindingFlags.SYNC_CREATE)

        def times_changed(*_a: Any) -> None:
            overnight.set_visible(ends.get_selected() <= starts.get_selected())

        def start_moved(*_a: Any) -> None:
            ends.set_selected((starts.get_selected() + 4) % 96)
            times_changed()

        starts.connect("notify::selected", start_moved)
        ends.connect("notify::selected", times_changed)
        times_changed()

        def save() -> bool:
            span = event_span(day.day, starts.get_selected() * 15, ends.get_selected() * 15)
            repeat = weekly.get_active()
            saved = self.attempt(
                lambda: self.store.add_event(
                    title.get_text(),
                    *span,
                    weekly=repeat,
                    until=until.day if repeat else None,
                    area=chosen_area(area),
                    course_id=course["id"] if course else None,
                )
            )
            if saved:
                self._shown = day.day
                self.attempt(self._fill_plan)
                if done:
                    self.attempt(done)
            return saved

        return form(
            self,
            _("New class") if course else _("New event"),
            _("Add"),
            save,
            title,
            box(day, area, across=True, gap=8),
            box(starts, text("–"), ends, overnight, across=True, gap=8),
            weekly,
            last,
        )

    # Habits -----------------------------------------------------------------

    def _habits_page(self) -> Gtk.Widget:
        self._habits = rows(_("No habits yet. Add one below."))
        self._report = rows(_("No habits yet. Add one below."))
        self._report_note = text("", "dim-label", wrap=True)
        self._months = box(across=True, gap=6, homogeneous=True)
        self._habit_views = Gtk.Stack(vexpand=True)
        self._habit_views.add_named(scroller(self._habits), "week")
        self._habit_views.add_named(
            box(self._report_note, self._months, scroller(self._report), gap=10), "report"
        )
        self._habit_view = choice(_("Show"), [_("This week"), _("This month"), _("This year")])
        self._habit_view.connect("notify::selected", lambda *_a: self.attempt(self._fill_habits))
        self._habit_entry = entry(_("Add a habit"), hexpand=True)
        self._habit_entry.connect("activate", lambda _e: self._add_habit())
        self._habit_goal = choice(
            _("Goal"), [self._habit_target(period, n) for period, n in HABIT_TARGETS]
        )
        return page_box(
            _("Habits"),
            self._habit_views,
            box(
                self._habit_entry,
                self._habit_goal,
                button(_("Add habit"), self._add_habit, "suggested-action"),
                across=True,
                gap=8,
            ),
            extra=self._habit_view,
        )

    @staticmethod
    def _habit_target(period: str, days: int) -> str:
        if period == "week" and days == 7:
            return _("Every day")
        once, more = {
            "week": (_("Once a week"), _("{n} days a week")),
            "month": (_("Once a month"), _("{n} days a month")),
            "year": (_("Once a year"), _("{n} days a year")),
        }[period]
        return once if days == 1 else more.format(n=days)

    def _add_habit(self) -> None:
        name = self._habit_entry.get_text().strip()
        if not name:
            self._habit_entry.grab_focus()
            return
        period, goal = HABIT_TARGETS[self._habit_goal.get_selected()]
        if self.attempt(lambda: self.store.add_habit(name, per_week=goal, period=period)):
            self._habit_entry.set_text("")
            self.attempt(self._fill_habits)

    @classmethod
    def _habit_note(cls, habit: dict[str, Any]) -> str:
        goal = cls._habit_target(habit["period"], habit["per_week"])
        if not habit["streak"]:
            return goal
        daily = habit["period"] == "week" and habit["per_week"] == 7
        streak = {
            "day": _("days in a row: {n}"),
            "week": _("weeks in a row: {n}"),
            "month": _("months in a row: {n}"),
            "year": _("years in a row: {n}"),
        }["day" if daily else habit["period"]]
        return f"{goal} · {streak.format(n=habit['streak'])}"

    def _fill_report(self, period: str) -> None:
        """How the habits went since the start of the month or year, best first."""
        found = self.store.habit_report(period_start(self._today, period), self._today)
        self._report.remove_all()
        for habit in found:
            words = _("{done} of {expected} days").format(
                done=habit["done"], expected=habit["expected"]
            )
            self._report.append(
                row(
                    box(
                        text(habit["name"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR),
                        meter(habit["name"], habit["percent"]),
                        gap=5,
                        hexpand=True,
                    ),
                    text(f"{words} · {habit['percent']}%", "numeric", valign=Gtk.Align.CENTER),
                )
            )
        checkins = self.store.checkins(period_start(self._today, period), self._today)
        self._months.set_visible(period == "year")
        while child := self._months.get_first_child():
            self._months.remove(child)
        ticks = self.store.habit_months(self._today.year)
        numbers = [_("Habits ticked: {n}").format(n=sum(h["done"] for h in found))]
        if period == "year" and any(ticks):
            names = [date(self._today.year, month, 1).strftime("%B") for month in range(1, 13)]
            best = max(ticks)
            numbers.append(_("Best month: {month}").format(month=names[ticks.index(best)]))
            for name, count in zip(names, ticks, strict=True):
                bar = meter(name, count * 100 // best)
                set_name(bar, f"{name}: {count}")
                self._months.append(
                    box(text(name[:3], "small"), bar, text(str(count), "small", "numeric"), gap=3)
                )
        self._report_note.set_label(" · ".join(filter(None, (*numbers, month_summary(checkins)))))

    def _fill_habits(self) -> None:
        view = self._habit_view.get_selected()
        self._habit_views.set_visible_child_name("report" if view else "week")
        if view:
            self._fill_report("month" if view == 1 else "year")
            return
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
                    lambda habit=habit: self.ask_delete(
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
        if not self.attempt(lambda: self.store.set_habit(habit_id, day, done)):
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
        return page_box(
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

    def start_focus(self, minutes: int, area: str = "") -> None:
        """Show the focus page and start the timer, unless one is running."""
        self.open_page("focus")
        if self._ends_at is None:
            self._length.set_selected(FOCUS_MINUTES.index(minutes))
            self._focus_area.set_selected(AREAS.index(area) + 1 if area else 0)
            self._toggle_focus()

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
        if self.attempt(lambda: self.store.log_focus(spent, area)):
            self.say(_("Focus saved: {n} min").format(n=spent))
            self.attempt(self._fill_balance)

    # Balance ----------------------------------------------------------------

    def _balance_page(self) -> Gtk.Widget:
        self._balance = rows("")
        return page_box(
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
            self.attempt(lambda: self.store.rate_area(area, score))
