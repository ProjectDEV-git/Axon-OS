"""Pages of Axon Today that are built the first time they are opened.

Steady, Study, Goals, Check-in and App time. Each is a box with ``refresh()``, which the
window calls whenever the page is shown.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from context_settings import set_switch, switch_on
from gi.repository import Adw, Gio, Gtk, Pango
from life_store import MOODS, move_quarter, period_start, quarter_of
from today_widgets import (
    N_,
    DateButton,
    _,
    area_chip,
    area_choice,
    box,
    button,
    choice,
    chosen_area,
    day_name,
    duration,
    entry,
    form,
    icon_button,
    meter,
    page_box,
    row,
    rows,
    scroller,
    set_name,
    text,
    time_choice,
)

if TYPE_CHECKING:
    from life_store import LifeStore

MOOD_NAMES = {1: N_("Rough"), 2: N_("Low"), 3: N_("Okay"), 4: N_("Good"), 5: N_("Great")}
STEADY_MINUTES = 15
HISTORY_DAYS = 14
LIMITS = (15, 30, 45, 60, 90, 120, 180, 240)


# Pure helpers ---------------------------------------------------------------


def elapsed(today: date) -> list[tuple[str, int]]:
    """How far through the week, month, quarter and year *today* is, in percent."""
    quarter = today.replace(month=(today.month - 1) // 3 * 3 + 1, day=1)
    spans = (
        (N_("Week"), period_start(today, "week"), 7),
        (N_("Month"), period_start(today, "month"), 31),
        (N_("Quarter"), quarter, 93),
        (N_("Year"), period_start(today, "year"), 366),
    )
    found = []
    for name, first, longest in spans:
        after = first + timedelta(days=longest)
        length = longest
        if name != "Week":
            length = (after.replace(day=1) - first).days
        found.append((name, ((today - first).days + 1) * 100 // length))
    return found


def next_task(
    tasks: list[dict[str, Any]], skipped: set[int], today: date
) -> tuple[dict[str, Any] | None, int]:
    """The one task to do now and how many more are due by *today*.

    Tasks put off come back once every other one has been put off too.
    """
    due = [task for task in tasks if task["due"] and task["due"] <= today.isoformat()]
    waiting = due or tasks
    fresh = [task for task in waiting if task["id"] not in skipped]
    chosen = next(iter(fresh or waiting), None)
    return chosen, max(0, len(due) - 1)


def month_summary(checkins: list[dict[str, Any]]) -> str:
    """The usual mood and average sleep of some check-ins, or an empty string."""
    moods = [c["mood"] for c in checkins if c["mood"]]
    sleep = [c["sleep"] for c in checkins if c["sleep"] is not None]
    parts = []
    if moods:
        usual = max(MOODS, key=lambda mood: (moods.count(mood), mood))
        parts.append(_("Most often: {mood}").format(mood=_(MOOD_NAMES[usual])))
    if sleep:
        parts.append(_("Average sleep: {n} h").format(n=round(sum(sleep) / len(sleep), 1)))
    return " · ".join(parts)


def app_names() -> dict[str, str]:
    """Names of installed apps by window class and desktop id, in lower case."""
    names: dict[str, str] = {}
    for info in Gio.AppInfo.get_all():
        ident = (info.get_id() or "").removesuffix(".desktop").lower()
        window_class = getattr(info, "get_startup_wm_class", lambda: None)()
        for key in (ident, (window_class or "").lower()):
            if key:
                names.setdefault(key, info.get_display_name())
    return names


# Pages ----------------------------------------------------------------------


class Page(Gtk.Box):
    """Base of the pages: *window* is the TodayWindow that shows them."""

    def __init__(self, window: Any) -> None:
        super().__init__()
        self.window = window
        self.store: LifeStore = window.store
        self.append(self.build())

    def build(self) -> Gtk.Widget:
        """Make the widgets once."""
        raise NotImplementedError

    def refresh(self) -> None:
        """Reload from the store."""
        raise NotImplementedError

    @property
    def today(self) -> date:
        """The day the window treats as today."""
        return self.window.today

    def change(self, action: Callable[[], Any]) -> bool:
        """Run a store action, then reload. False if it failed."""
        done = self.window.attempt(action)
        if done:
            self.refresh()
        return done

    def delete_button(
        self, name: str, title: str, body: str, action: Callable[[], Any]
    ) -> Gtk.Button:
        """A bin that asks first."""
        return icon_button(
            "user-trash-symbolic",
            _("Delete {title}").format(title=name),
            lambda: self.window.ask_delete(title, body, action),
        )

    def setting(self, key: str, name: str) -> Gtk.Switch:
        """A switch for *key* in the settings of the Context service."""
        made = Gtk.Switch(active=switch_on(key), valign=Gtk.Align.CENTER)
        set_name(made, name)
        made.connect(
            "notify::active",
            lambda *_a: self.window.attempt(lambda: set_switch(key, made.get_active())),
        )
        return made


class SteadyPage(Page):
    """One task at a time, and a place to park stray thoughts."""

    def build(self) -> Gtk.Widget:
        self._skipped: set[int] = set()
        self._task: dict[str, Any] | None = None
        self.title = Gtk.Label(
            css_classes=["title-1"],
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            max_width_chars=28,
        )
        self.note = Gtk.Label(css_classes=["dim-label"], wrap=True)
        self.keys = box(
            button(_("Done"), self.finish, "suggested-action", "pill"),
            button(
                _("Focus for {n} minutes").format(n=STEADY_MINUTES),
                lambda: self.window.start_focus(
                    STEADY_MINUTES, self._task["area"] if self._task else ""
                ),
                "pill",
            ),
            button(_("Not now"), self.skip, "pill"),
            across=True,
            gap=8,
            halign=Gtk.Align.CENTER,
        )
        self.thought = entry(_("Something else on your mind? Park it here"), hexpand=True)
        self.thought.connect("activate", lambda _e: self.park())
        return page_box(
            _("One thing at a time"),
            box(self.note, self.title, self.keys, gap=18, vexpand=True, valign=Gtk.Align.CENTER),
            box(self.thought, button(_("Save for later"), self.park), across=True, gap=8),
        )

    def refresh(self) -> None:
        self._task, more = next_task(self.store.tasks(), self._skipped, self.today)
        self.keys.set_visible(self._task is not None)
        if self._task is None:
            self.title.set_label(_("Nothing to do"))
            self.note.set_label(_("Enjoy it, or add a task below."))
            return
        self.title.set_label(self._task["title"])
        self.note.set_label(
            _("After this, {n} more for today").format(n=more) if more else _("Just this one")
        )

    def finish(self) -> None:
        """Finish the task shown and move on."""
        task = self._task
        if task:
            self.change(lambda: self.store.set_task_done(task["id"]))

    def skip(self) -> None:
        """Show another task; this one comes back later."""
        if self._task:
            if self._task["id"] in self._skipped:
                self._skipped.clear()
            self._skipped.add(self._task["id"])
            self.refresh()

    def park(self) -> None:
        """Save the thought as a task without a date."""
        thought = self.thought.get_text().strip()
        if not thought:
            self.thought.grab_focus()
        elif self.change(lambda: self.store.add_task(thought)):
            self.thought.set_text("")
            self.window.say(_("Saved for later"))


class StudyPage(Page):
    """Exams, courses and the weekly timetable."""

    def build(self) -> Gtk.Widget:
        self.exams = rows(_("No exams yet."))
        self.courses = rows(_("No courses yet. Add one to plan its classes and assignments."))
        self.timetable = rows(_("No classes yet. Add them from a course."))
        heading = {"across": True, "margin_top": 10}
        self.reminders = self.setting("remind_due", _("Remind me"))
        return page_box(
            _("Study"),
            scroller(
                box(
                    box(
                        text(_("Courses"), "heading", hexpand=True),
                        button(_("Add course…"), self.new_course),
                        across=True,
                    ),
                    self.courses,
                    box(
                        text(_("Exams"), "heading", hexpand=True),
                        button(_("Add exam…"), self.new_exam),
                        **heading,
                    ),
                    self.exams,
                    box(
                        text(
                            _("Remind me each morning, and an hour before an exam"),
                            hexpand=True,
                            wrap=True,
                        ),
                        self.reminders,
                        across=True,
                        gap=10,
                    ),
                    box(text(_("Timetable"), "heading"), **heading),
                    self.timetable,
                    gap=6,
                )
            ),
        )

    def refresh(self) -> None:
        self._courses = self.store.courses()
        self.courses.remove_all()
        for course in self._courses:
            self.courses.append(self._course_row(course))
        self.exams.remove_all()
        for exam in self.store.exams(self.today):
            self.exams.append(self._exam_row(exam))
        self.timetable.remove_all()
        monday = period_start(self.today, "week")
        for offset in range(7):
            day = monday + timedelta(days=offset)
            classes = [e for e in self.store.events(day, day) if e["course_id"]]
            if classes:
                self.timetable.append(self._day_row(day, classes))

    def _course_row(self, course: dict[str, Any]) -> Gtk.ListBoxRow:
        total = course["open"] + course["done"]
        work = _("{done} of {total} assignments done").format(done=course["done"], total=total)
        detail = (course["teacher"], course["room"], work if total else _("No assignments"))
        return row(
            box(
                text(course["name"], ellipsize=Pango.EllipsizeMode.END),
                text(" · ".join(filter(None, detail)), "small", "dim-label", wrap=True),
                hexpand=True,
            ),
            button(
                _("Add assignment…"),
                lambda: self.window.task_dialog(project=course["name"], done=self.refresh),
                "flat",
            ),
            button(
                _("Add class…"),
                lambda: self.window.event_dialog(course=course, done=self.refresh),
                "flat",
            ),
            self.delete_button(
                course["name"],
                _("Delete this course?"),
                _("“{name}” and its classes are deleted. Its assignments and exams stay.").format(
                    name=course["name"]
                ),
                lambda: self.store.delete_course(course["id"]),
            ),
        )

    def _exam_row(self, exam: dict[str, Any]) -> Gtk.ListBoxRow:
        starts = datetime.fromisoformat(exam["starts"])
        day = day_name(starts.date(), self.today)
        detail = (f"{day}, {starts:%H:%M}", exam["course"], exam["room"])
        left = (starts.date() - self.today).days
        made: list[Gtk.Widget] = [
            box(
                text(exam["title"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR),
                text(" · ".join(filter(None, detail)), "small", "dim-label", wrap=True),
                hexpand=True,
            )
        ]
        if left >= 0:
            made.append(
                text(
                    _("Days left: {n}").format(n=left), "chip", "area-none", valign=Gtk.Align.CENTER
                )
            )
        made.append(
            self.delete_button(
                exam["title"],
                _("Delete this exam?"),
                exam["title"],
                lambda: self.store.delete_exam(exam["id"]),
            )
        )
        return row(*made)

    def _day_row(self, day: date, classes: list[dict[str, Any]]) -> Gtk.ListBoxRow:
        rooms = {course["id"]: course["room"] for course in self._courses}
        lines = [
            " · ".join(
                filter(
                    None,
                    (
                        f"{event['starts'][-5:]} – {event['ends'][-5:]}",
                        event["title"],
                        rooms.get(event["course_id"], ""),
                    ),
                )
            )
            for event in classes
        ]
        return row(
            text(f"{day:%A}", width_request=110, yalign=0),
            text("\n".join(lines), "numeric", wrap=True, hexpand=True),
        )

    def new_course(self) -> Adw.Dialog:
        """Ask for a course."""
        name, teacher, room = entry(_("Course name")), entry(_("Teacher")), entry(_("Room"))
        return form(
            self.window,
            _("New course"),
            _("Add"),
            lambda: self.change(
                lambda: self.store.add_course(name.get_text(), teacher.get_text(), room.get_text())
            ),
            name,
            teacher,
            room,
        )

    def new_exam(self) -> Adw.Dialog:
        """Ask for an exam."""
        title, room = entry(_("Exam name")), entry(_("Room"))
        day, starts = DateButton(self.today), time_choice(_("Starts"), 9 * 4)
        course = choice(_("Course"), [_("No course"), *(c["name"] for c in self._courses)])

        def save() -> bool:
            index, minute = course.get_selected(), starts.get_selected() * 15
            moment = datetime(day.day.year, day.day.month, day.day.day) + timedelta(minutes=minute)
            course_id = self._courses[index - 1]["id"] if index else None
            return self.change(
                lambda: self.store.add_exam(title.get_text(), moment, course_id, room.get_text())
            )

        when = box(day, starts, across=True, gap=8)
        return form(self.window, _("New exam"), _("Add"), save, title, when, course, room)


class GoalsPage(Page):
    """Goals by quarter, and how much of the year is left for them."""

    def build(self) -> Gtk.Widget:
        self.quarter = quarter_of(self.today)
        self.bars = box(across=True, gap=18, homogeneous=True)
        self.name = text("", "heading", hexpand=True)
        self.goals = rows(_("No goals for this quarter yet."))
        self.new = entry(_("Add a goal"), hexpand=True)
        self.new.connect("activate", lambda _e: self.add())
        self.area = area_choice()
        return page_box(
            _("Goals"),
            self.bars,
            box(
                self.name,
                icon_button("go-previous-symbolic", _("Previous quarter"), lambda: self.move(-1)),
                icon_button("go-next-symbolic", _("Next quarter"), lambda: self.move(1)),
                across=True,
                margin_top=8,
            ),
            scroller(self.goals),
            box(
                self.new,
                self.area,
                button(_("Add goal"), self.add, "suggested-action"),
                across=True,
                gap=8,
            ),
        )

    def refresh(self) -> None:
        while child := self.bars.get_first_child():
            self.bars.remove(child)
        for name, percent in elapsed(self.today):
            label = _("{period}: {n}% passed").format(period=_(name), n=percent)
            self.bars.append(box(text(label, "small", "dim-label"), meter(_(name), percent), gap=4))
        year, part = self.quarter.split("-Q")
        self.name.set_label(_("Quarter {n}, {year}").format(n=part, year=year))
        self.goals.remove_all()
        for goal in self.store.goals(self.quarter):
            self.goals.append(self._goal_row(goal))

    def _goal_row(self, goal: dict[str, Any]) -> Gtk.ListBoxRow:
        title = text(goal["title"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        bar = meter(goal["title"], goal["progress"], hexpand=True)
        progress = Gtk.SpinButton.new_with_range(0, 100, 10)
        progress.set_value(goal["progress"])
        progress.set_valign(Gtk.Align.CENTER)
        set_name(progress, _("Progress of {title} in percent").format(title=goal["title"]))

        def changed(_spin: Gtk.SpinButton) -> None:
            percent = progress.get_value_as_int()
            if self.window.attempt(lambda: self.store.set_goal_progress(goal["id"], percent)):
                bar.set_value(percent)
                set_name(bar, f"{goal['title']}: {percent}%")
                (title.add_css_class if percent == 100 else title.remove_css_class)("done")

        progress.connect("value-changed", changed)
        if goal["progress"] == 100:
            title.add_css_class("done")
        made: list[Gtk.Widget] = [box(title, bar, gap=6, hexpand=True)]
        if goal["area"]:
            made.append(area_chip(goal["area"]))
        made += [
            progress,
            text("%"),
            self.delete_button(
                goal["title"],
                _("Delete this goal?"),
                goal["title"],
                lambda: self.store.delete_goal(goal["id"]),
            ),
        ]
        return row(*made)

    def move(self, step: int) -> None:
        """Show the quarter *step* quarters away."""
        self.quarter = move_quarter(self.quarter, step)
        self.window.attempt(self.refresh)

    def add(self) -> None:
        """Add the typed goal to the quarter shown."""
        title = self.new.get_text().strip()
        if not title:
            self.new.grab_focus()
        elif self.change(lambda: self.store.add_goal(title, self.quarter, chosen_area(self.area))):
            self.new.set_text("")


class CheckInPage(Page):
    """Mood, sleep and a note for each day."""

    def build(self) -> Gtk.Widget:
        self._day: date | None = None
        self.moods: dict[int, Gtk.ToggleButton] = {}
        keys = box(across=True, gap=6)
        first = None
        for mood in MOODS:
            key = Gtk.ToggleButton(
                label=_(MOOD_NAMES[mood]), css_classes=["day", "word"], group=first
            )
            first = first or key
            key.connect("toggled", self._on_mood)
            self.moods[mood] = key
            keys.append(key)
        hours = [_("Not logged"), *(f"{half / 2:g} h" for half in range(49))]
        self.sleep = choice(_("Sleep"), hours)
        self.sleep.connect("notify::selected", lambda *_a: self.save())
        self.note = entry(_("A line about today"), hexpand=True)
        self.note.connect("activate", lambda _e: self.save(told=True))
        self.summary = text("", "dim-label")
        self.history = rows(_("Nothing here yet."))
        return page_box(
            _("How was today?"),
            keys,
            box(text(_("Hours slept last night")), self.sleep, across=True, gap=10),
            box(
                self.note,
                button(_("Save note"), lambda: self.save(told=True)),
                across=True,
                gap=8,
            ),
            box(
                text(_("Last {n} days").format(n=HISTORY_DAYS), "heading", hexpand=True),
                self.summary,
                across=True,
                margin_top=10,
            ),
            scroller(self.history),
        )

    def refresh(self) -> None:
        first = self.today - timedelta(days=HISTORY_DAYS - 1)
        found = self.store.checkins(first, self.today)
        if self._day != self.today:
            self._show_day(next((c for c in found if c["day"] == self.today.isoformat()), None))
        self.summary.set_label(month_summary(found))
        self.history.remove_all()
        for checkin in found:
            mood = _(MOOD_NAMES[checkin["mood"]]) if checkin["mood"] else ""
            sleep = (
                "" if checkin["sleep"] is None else _("{n:g} h sleep").format(n=checkin["sleep"])
            )
            self.history.append(
                row(
                    text(
                        day_name(date.fromisoformat(checkin["day"]), self.today), width_request=110
                    ),
                    box(
                        text(" · ".join(filter(None, (mood, sleep))) or _("No mood logged")),
                        *(
                            [text(checkin["note"], "dim-label", wrap=True)]
                            if checkin["note"]
                            else []
                        ),
                        hexpand=True,
                    ),
                )
            )

    def _show_day(self, saved: dict[str, Any] | None) -> None:
        """Fill the controls for a new day without saving them again."""
        self._day = None
        for mood, key in self.moods.items():
            key.set_active(bool(saved and saved["mood"] == mood))
        slept = saved["sleep"] if saved else None
        self.sleep.set_selected(0 if slept is None else round(slept * 2) + 1)
        self.note.set_text(saved["note"] if saved else "")
        self._day = self.today

    def _on_mood(self, key: Gtk.ToggleButton) -> None:
        if key.get_active():
            self.save()

    def save(self, told: bool = False) -> None:
        """Save what the controls show; *told* confirms it on screen."""
        day = self._day
        if day is None:
            return
        mood = next((m for m, key in self.moods.items() if key.get_active()), None)
        index = self.sleep.get_selected()
        slept = (index - 1) / 2 if index else None
        if (
            self.change(lambda: self.store.check_in(day, mood, slept, self.note.get_text()))
            and told
        ):
            self.window.say(_("Note saved"))


class AppTimePage(Page):
    """Time spent in each app, with optional daily limits."""

    def build(self) -> Gtk.Widget:
        self._names = app_names()
        self.enabled = self.setting("track_app_time", _("Count time in apps"))
        self.apps = rows(_("Nothing counted yet. Come back after using an app for a few minutes."))
        return page_box(
            _("Time in apps"),
            box(
                box(
                    text(_("Count time in apps")),
                    text(
                        _("Only the app's name and minutes are saved, and only on this computer."),
                        "small",
                        "dim-label",
                        wrap=True,
                    ),
                    hexpand=True,
                ),
                self.enabled,
                across=True,
                gap=10,
            ),
            scroller(self.apps),
            button(
                _("Clear history…"),
                lambda: self.window.ask_delete(
                    _("Clear time in apps?"),
                    _("All counted time is deleted. Your limits stay."),
                    self.store.clear_app_time,
                ),
                halign=Gtk.Align.END,
            ),
        )

    def refresh(self) -> None:
        now = {a["app"]: a["minutes"] for a in self.store.app_minutes(self.today, self.today)}
        week = self.store.app_minutes(self.today - timedelta(days=6), self.today)
        self.apps.remove_all()
        for app in sorted(week, key=lambda a: (-now.get(a["app"], 0), -a["minutes"])):
            self.apps.append(self._app_row(app, now.get(app["app"], 0)))

    def _app_row(self, app: dict[str, Any], minutes: int) -> Gtk.ListBoxRow:
        name = self._names.get(app["app"].lower(), app["app"])
        limit = app["limit"]
        note = _("Today: {today} · Last 7 days: {week}").format(
            today=duration(minutes), week=duration(app["minutes"])
        )
        over = bool(limit and minutes >= limit)
        if over:
            note = _("Limit reached · {note}").format(note=note)
        words = [text(name), text(note, "small", "late" if over else "dim-label", wrap=True)]
        if limit:
            words.append(meter(name, min(100, minutes * 100 // limit)))
        known = sorted({*LIMITS, *([limit] if limit else [])})
        limits = choice(
            _("Daily limit for {app}").format(app=name),
            [_("No limit"), *(_("Limit: {time}").format(time=duration(m)) for m in known)],
            known.index(limit) + 1 if limit else 0,
        )
        limits.set_valign(Gtk.Align.CENTER)

        def changed(*_a: Any) -> None:
            index = limits.get_selected()
            self.change(
                lambda: self.store.set_app_limit(app["app"], known[index - 1] if index else None)
            )

        limits.connect("notify::selected", changed)
        return row(box(*words, gap=3, hexpand=True), limits)
