#!/usr/bin/env python3
"""Working sample of the Workstation look for the Axon desktop.

Run ``python3 prototypes/workstation/desktop.py`` (F11 for full screen). It is a design
sample and does not ship: Today uses the real life store on a temporary database, while
Files, Terminal, Games and the assistant hold sample content.
"""

import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "services"))
from life_store import AREAS, LifeStore

INK = "#15151C"
# tab, chrome, desktop, selection
THEMES = {
    "Studio": ("#F4C430", "#D3D3DD", "#3D6A8A", "#2C4FA3"),
    "Clay": ("#E9977D", "#E6DED6", "#4F5D4A", "#8A3B22"),
    "Iris": ("#A89CE0", "#DAD7E8", "#3B3560", "#4B3F94"),
    "Mint": ("#6FC2B4", "#D3DDDA", "#2F4A48", "#1F6458"),
}
LIGHT = {"fg": INK, "dim": "#54545F", "win": "#F2F2F5", "side": "#DCDCE4", "line": "#C3C3CF", "edge": INK, "field": INK}
DARK = {"fg": "#F1F1F5", "dim": "#B4B4C2", "win": "#26262E", "side": "#1D1D24", "line": "#474753", "edge": "#08080B", "field": "#9494A3"}
DARK_CHROME = "#383843"
AREA_COLOURS = {
    "study": "#A9CBE8", "work": "#C9C9D6", "health": "#A5D8A7",
    "people": "#F4C430", "play": "#F0A3B5", "rest": "#C8B8E6",
}  # fmt: skip
APPS = {
    "today": ("Today", 130, 90, 800, 560),
    "files": ("Files", 700, 40, 520, 340),
    "terminal": ("Terminal", 150, 60, 620, 380),
    "assistant": ("Assistant", 720, 200, 440, 380),
    "games": ("Games", 220, 80, 640, 380),
    "settings": ("Settings", 420, 140, 460, 330),
}
SPACES = {"Study": ("files", "today"), "Code": ("assistant", "terminal"), "Play": ("games",)}


def palette(theme: str, dark: bool) -> dict[str, str]:
    """Return every named colour for one theme in its light or dark style."""
    tab, chrome, desk, sel = THEMES[theme]
    base = DARK if dark else LIGHT
    return {
        **base, "tab": tab, "chrome": DARK_CHROME if dark else chrome,
        "desk": desk, "sel": sel, "focus": tab if dark else sel,
    }  # fmt: skip


def contrast(a: str, b: str) -> float:
    """Return the WCAG contrast ratio between two hex colours."""

    def luminance(colour: str) -> float:
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def check() -> None:
    """Fail if any theme has text or field outlines below WCAG AA."""
    for theme in THEMES:
        for dark in (False, True):
            p = palette(theme, dark)
            pairs = [(p["fg"], p[b]) for b in ("win", "side", "chrome")]
            pairs += [(p["dim"], p["win"]), (INK, p["tab"]), ("#FFFFFF", p["sel"]), ("#FFFFFF", p["desk"])]
            assert contrast(p["field"], p["win"]) >= 3, f"{theme} dark={dark}: field outline"
            for text, ground in pairs:
                ratio = contrast(text, ground)
                assert ratio >= 4.5, f"{theme} dark={dark}: {text} on {ground} is {ratio:.2f}"
    for colour in AREA_COLOURS.values():
        assert contrast(INK, colour) >= 4.5, colour


CSS = """
* { border-radius: 0; text-shadow: none; -gtk-icon-shadow: none; }
window.desktop, popover, tooltip { font-family: "Nimbus Sans", "Liberation Sans", sans-serif; font-size: 10.5pt; color: @fg; }
.desk { background: @desk; }
.mono { font-family: "Adwaita Mono", "DejaVu Sans Mono", monospace; font-size: 10pt; }
.dim { color: @dim; font-size: 9pt; }
/* The padding and ground make GTK redraw the row Nimbus letters poke into */
/* Bold caps draw a pixel outside the area GTK repaints; the unseen shadow widens that area. */
.h { font-weight: bold; font-size: 12.5pt; text-shadow: 0 0 2px @win; }
.timer { font-weight: bold; font-size: 40pt; font-feature-settings: "tnum"; }
.num { font-feature-settings: "tnum"; }
.done { color: @dim; text-decoration: line-through; }

button { background: @chrome; color: @fg; border: 1px solid @edge; box-shadow: inset 1px 1px alpha(white, 0.35);
  padding: 5px 12px; min-height: 22px; font-weight: normal; transition: background-color 100ms ease-out; }
button:hover { background: mix(@chrome, @win, 0.55); }
button:active, button:checked { background: @tab; color: #15151C; box-shadow: inset 1px 1px alpha(black, 0.18); }
button:disabled { opacity: 0.5; }
button.go { background: @sel; color: white; box-shadow: none; font-weight: bold; }
button.go:hover { background: shade(@sel, 1.12); }
button.go:active { background: shade(@sel, 0.85); color: white; }
*:focus-visible { outline: 2px solid @focus; outline-offset: 1px; }
entry { background: @win; color: @fg; border: 1px solid @field; box-shadow: inset 1px 1px alpha(black, 0.12);
  outline: none; padding: 5px 9px; caret-color: @focus; }
entry:focus-within { outline: 2px solid @focus; outline-offset: -1px; }
selection { background: @sel; color: white; }
check { background: @win; border: 1px solid @field; box-shadow: none; color: white; min-width: 16px; min-height: 16px; }
check:checked { background: @sel; }
/* Nimbus Sans sits high in its line box */
button label, .tab label, .side label, .chip, tooltip label, entry > text { padding-top: 0.15em; }
separator { background: @line; }
scrolledwindow, list, stack, flowbox, viewport { background: none; }

.win { animation: open 140ms cubic-bezier(0.23, 1, 0.32, 1); }
@keyframes open { from { opacity: 0; transform: scale(0.98); } }
.tab { background: @chrome; color: @fg; border: 1px solid @edge; border-bottom: none; padding: 0 3px 0 12px;
  min-height: 32px; min-width: 230px; box-shadow: inset 1px 1px alpha(white, 0.35); }
.active .tab { background: @tab; color: #15151C; font-weight: bold; box-shadow: inset 1px 1px alpha(white, 0.55); }
.tab button { background: none; border: none; box-shadow: none; color: inherit; padding: 0; min-width: 26px; min-height: 26px; }
.tab button:hover { background: alpha(currentColor, 0.14); }
.tab button:active { background: alpha(currentColor, 0.26); }
.active .tab button:focus-visible { outline-color: #15151C; outline-offset: -3px; }
.body { background: @win; border: 1px solid @edge; box-shadow: 0 6px 16px alpha(black, 0.28); }
.side { background: @side; border-right: 1px solid @edge; padding: 8px; }
.side row { padding: 7px 10px; }
.side row:hover { background: alpha(@fg, 0.07); }
.side row:selected { background: @sel; color: white; }
.rows > row, .rows > box { border-bottom: 1px solid @line; padding: 9px 2px; }
.rows > row:hover { background: none; }
.screen { background: #1E1E28; color: #E9E9F0; padding: 14px; }
.grip { min-width: 16px; min-height: 16px; border-right: 3px solid @dim; border-bottom: 3px solid @dim; margin: 4px; }

.bar { background: @chrome; border-top: 1px solid @edge; box-shadow: inset 0 1px alpha(white, 0.35); padding: 6px 10px; }
.bar button { min-height: 32px; }
.bar button.flat, .bar menubutton > button { background: none; border-color: transparent; box-shadow: none; }
.bar button.flat:hover, .bar menubutton > button:hover { background: alpha(@fg, 0.10); }
.bar .app { padding: 4px 8px; border: 1px solid transparent; background: none; box-shadow: none; }
.bar .app:hover { background: alpha(@fg, 0.10); }
.bar .app.running { background: mix(@chrome, @win, 0.6); border-color: @edge; }
.bar .app.current, .bar menubutton > button:checked { background: @tab; border-color: @edge; color: #15151C; }
.bar .linked > button:not(:first-child) { border-left: none; }

.icon { background: none; border: 1px solid transparent; box-shadow: none; padding: 6px 4px; min-width: 88px; }
.desk-icons .icon { color: white; }
.icon:hover { background: alpha(currentColor, 0.12); }
.icon:active { background: alpha(currentColor, 0.24); color: inherit; }
popover > contents { background: @win; color: @fg; border: 1px solid @edge; padding: 14px; box-shadow: 0 6px 16px alpha(black, 0.28); }
popover > arrow { background: none; border: none; }
popover .icon, .plain { background: none; border-color: transparent; box-shadow: none; }
.plain:hover { background: alpha(@fg, 0.08); }
tooltip { background: @fg; color: @win; }
.swatch { padding: 3px; background: none; }
.swatch:checked { background: @fg; }
.chip { color: #15151C; font-size: 9pt; padding: 2px 7px; }
.event { color: #15151C; border: 1px solid @edge; padding: 4px 8px; font-weight: bold; }
.now { background: @focus; }
.day { padding: 0; min-width: 26px; min-height: 26px; }
"""


def css_for(theme: str, dark: bool) -> str:
    """Return the stylesheet for a theme, colours first."""
    colours = "".join(f"@define-color {k} {v};\n" for k, v in palette(theme, dark).items())
    areas = "".join(f".area-{k} {{ background: {v}; }}\n" for k, v in AREA_COLOURS.items())
    strips = "".join(
        f".{name}-{i} {{ background: {colour}; min-width: 20px; min-height: 30px; }}\n"
        for name, row in THEMES.items()
        for i, colour in enumerate(row[:3])
    )
    return colours + CSS + areas + strips


def picture(name: str, size: int) -> Gtk.Image:
    """Return one of the sample's own icons."""
    image = Gtk.Image.new_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(str(HERE / "icons" / f"{name}.svg"))))
    image.set_pixel_size(size)
    return image


def text(value: str, *classes: str, **props) -> Gtk.Label:
    """Return a left-aligned label."""
    return Gtk.Label(label=value, css_classes=list(classes), **{"xalign": 0, **props})


def box(*children: Gtk.Widget, across: bool = False, gap: int = 0, **props) -> Gtk.Box:
    """Return a box holding the children."""
    way = Gtk.Orientation.HORIZONTAL if across else Gtk.Orientation.VERTICAL
    holder = Gtk.Box(orientation=way, spacing=gap, **props)
    for child in children:
        holder.append(child)
    return holder


def scroller(child: Gtk.Widget, **props) -> Gtk.ScrolledWindow:
    """Return a vertical scroller."""
    return Gtk.ScrolledWindow(child=child, hscrollbar_policy=Gtk.PolicyType.NEVER, **{"vexpand": True, **props})


def clear(holder: Gtk.Widget) -> None:
    """Remove every child of a box or list."""
    while child := holder.get_first_child():
        holder.remove(child)


def button(label: str, action, *classes: str, **props) -> Gtk.Button:
    """Return a button that calls ``action`` without arguments."""
    made = Gtk.Button(label=label, css_classes=list(classes), **props)
    made.connect("clicked", lambda _b: action())
    return made


def sample_store() -> LifeStore:
    """Return a life store on a temporary file, filled with sample data."""
    folder = tempfile.TemporaryDirectory(prefix="axon-sample-")
    store = LifeStore(Path(folder.name) / "life.db")
    store.sample_folder = folder  # removed when the store goes away
    today = date.today()
    day = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    for title, due, area in (
        ("Finish physics lab report", 0, "study"),
        ("Review the parser pull request", 0, "work"),
        ("Read chapter 6, cell biology", 1, "study"),
        ("Call grandma", 2, "people"),
    ):
        store.add_task(title, due=day(due), area=area)
    for title, start, end, area in (
        ("Calculus lecture", "09:00", "10:30", "study"),
        ("Focus: lab report", "11:00", "12:00", "study"),
        ("Team stand-up", "13:00", "14:00", "work"),
        ("Gym", "15:00", "16:30", "health"),
        ("Raid night", "17:30", "19:30", "play"),
    ):
        store.add_event(title, f"{day(0)}T{start}", f"{day(0)}T{end}", area=area)
    for name, per_week, area, days in (
        ("Read 20 minutes", 7, "study", 4), ("Stretch", 5, "health", 2), ("In bed by 23:30", 7, "rest", 3),
    ):  # fmt: skip
        habit = store.add_habit(name, per_week=per_week, area=area)
        for back in range(1, days + 1):
            store.set_habit(habit, day(-back))
    store.log_focus(75, "study")
    store.log_focus(40, "work")
    return store


class Today(Gtk.Box):
    """Tasks, the day's plan, habits and focus time from the life store."""

    def __init__(self, store: LifeStore) -> None:
        """Build the three pages."""
        super().__init__()
        self.store = store
        self.left = 0
        self.timer = 0
        pages = Gtk.Stack(hexpand=True)
        names = ("Today", "Habits", "Focus")
        for name, page in zip(names, (self._day(), self._habits(), self._focus()), strict=True):
            pages.add_named(page, name)
        side = Gtk.ListBox(css_classes=["side"], width_request=140)
        for name in names:
            side.append(text(name))
        side.connect("row-selected", lambda _l, row: row and pages.set_visible_child_name(names[row.get_index()]))
        side.select_row(side.get_row_at_index(0))
        self.append(side)
        self.append(pages)
        self.connect("unrealize", lambda *_: self._stop())

    def _day(self) -> Gtk.Widget:
        self.list = Gtk.ListBox(css_classes=["rows"], selection_mode=Gtk.SelectionMode.NONE)
        entry = Gtk.Entry(placeholder_text="Add a task for today", max_length=200)
        entry.connect("activate", self._add)
        self._tasks()
        tasks = box(text("To do", "h"), scroller(self.list), entry, gap=8, hexpand=True)
        heading = f"{date.today():%A} {date.today().day} {date.today():%B}"
        plan = box(text(heading, "h"), scroller(self._plan()), gap=8, width_request=290)
        return box(tasks, plan, across=True, gap=22, margin_start=20, margin_end=16, margin_top=16, margin_bottom=16)

    def _add(self, entry: Gtk.Entry) -> None:
        if entry.get_text().strip():
            self.store.add_task(entry.get_text().strip(), due=date.today().isoformat())
            entry.set_text("")
            self._tasks()

    def _tasks(self) -> None:
        clear(self.list)
        near = {date.today().isoformat(): "Today", (date.today() + timedelta(days=1)).isoformat(): "Tomorrow"}
        for task in self.store.tasks():
            title = text(task["title"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
            due = task["due"] and (near.get(task["due"]) or f"{date.fromisoformat(task['due']):%A}")
            tick = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            tick.update_property([Gtk.AccessibleProperty.LABEL], [f"Done: {task['title']}"])
            tick.connect("toggled", self._tick, task["id"], title)
            row = box(tick, box(title, text(due or "No date", "dim"), gap=2, hexpand=True), across=True, gap=10)
            if task["area"]:
                row.append(text(task["area"].title(), "chip", f"area-{task['area']}", valign=Gtk.Align.CENTER))
            self.list.append(Gtk.ListBoxRow(child=row, activatable=False, focusable=False))
        self.list.set_placeholder(text("Nothing left to do. Add a task below.", "dim", margin_top=12))

    def _tick(self, tick: Gtk.CheckButton, task_id: int, title: Gtk.Label) -> None:
        self.store.set_task_done(task_id, tick.get_active())
        (title.add_css_class if tick.get_active() else title.remove_css_class)("done")

    def _plan(self) -> Gtk.Widget:
        first, hour_px, width = 8, 40, 224
        plan = Gtk.Fixed()
        for hour in range(first, 23):
            y = (hour - first) * hour_px
            plan.put(text(f"{hour:02}", "dim", "num"), 0, y)
            plan.put(Gtk.Separator(width_request=width + 6), 28, y)

        def y_of(moment: datetime) -> float:
            return (moment.hour + moment.minute / 60 - first) * hour_px

        # Drawn under the events so it never crosses their titles.
        now = datetime.now()
        if first <= now.hour < 23:
            plan.put(Gtk.Box(css_classes=["now"], width_request=width + 6, height_request=2), 28, y_of(now))
        for event in self.store.events(date.today().isoformat(), date.today().isoformat()):
            starts, ends = (datetime.fromisoformat(event[k]) for k in ("starts", "ends"))
            block = text(event["title"], "event", f"area-{event['area'] or 'work'}", yalign=0)
            block.set_size_request(width, int(y_of(ends) - y_of(starts)))
            block.set_tooltip_text(f"{starts:%H:%M} to {ends:%H:%M}")
            plan.put(block, 34, y_of(starts))
        return plan

    def _habits(self) -> Gtk.Widget:
        rows = box(css_classes=["rows"])
        monday = date.today() - timedelta(days=date.today().weekday())

        def fill() -> None:
            clear(rows)
            for habit in self.store.habits():
                days = box(across=True, gap=4)
                for n in range(7):
                    day = monday + timedelta(days=n)
                    mark = Gtk.ToggleButton(label=f"{day:%a}"[0], css_classes=["day"], sensitive=day <= date.today())
                    mark.set_active(day.isoformat() in habit["this_week"])
                    mark.set_tooltip_text(f"{day:%A}")
                    mark.connect("toggled", flip, habit["id"], day.isoformat())
                    days.append(mark)
                label = f"{habit['streak']} in a row" if habit["streak"] else "Start today"
                rows.append(box(box(text(habit["name"]), text(label, "dim"), gap=2, hexpand=True), days, across=True))

        def flip(mark: Gtk.ToggleButton, habit_id: int, day: str) -> None:
            self.store.set_habit(habit_id, day, mark.get_active())
            GLib.idle_add(fill)

        fill()
        return box(text("This week", "h"), scroller(rows), gap=8, margin_start=20, margin_end=20, margin_top=16)

    def _focus(self) -> Gtk.Widget:
        self.clock = text("25:00", "timer")
        self.area = Gtk.DropDown.new_from_strings([a.title() for a in AREAS])
        self.toggle = button("Start focus", self._toggle, "go", halign=Gtk.Align.START)
        self.minutes = box(css_classes=["rows"])
        self._totals()
        return box(
            text("Focus", "h"), self.clock, box(self.area, self.toggle, across=True, gap=8),
            text("This week", "h", margin_top=22), self.minutes,
            gap=8, margin_start=20, margin_end=20, margin_top=16,
        )  # fmt: skip

    def _totals(self) -> None:
        clear(self.minutes)
        for area, row in self.store.balance().items():
            if row["minutes"]:
                name = text(area.title(), hexpand=True)
                self.minutes.append(box(name, text(f"{row['minutes']} min", "num"), across=True))

    def _toggle(self) -> None:
        if self.timer:
            self._stop()
            return
        self.left = 25 * 60
        self.timer = GLib.timeout_add_seconds(1, self._second)
        self.toggle.set_label("Stop and save")

    def _second(self) -> bool:
        self.left -= 1
        self.clock.set_label(f"{self.left // 60:02}:{self.left % 60:02}")
        if self.left <= 0:
            self._stop()
        return bool(self.timer)

    def _stop(self) -> None:
        if not self.timer:
            return
        GLib.source_remove(self.timer)
        self.timer = 0
        if spent := (25 * 60 - self.left) // 60:
            self.store.log_focus(spent, AREAS[self.area.get_selected()])
            self._totals()
        self.clock.set_label("25:00")
        self.toggle.set_label("Start focus")


class Window(Gtk.Box):
    """One movable window inside the sample desktop."""

    def __init__(self, desktop: "Desktop", app: str, content: Gtk.Widget) -> None:
        """Build the title tab and the frame around ``content``."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["win"])
        title, self.x, self.y, self.w, self.h = APPS[app]
        self.desktop, self.app, self.full = desktop, app, False
        tab = box(text(title, hexpand=True), across=True, css_classes=["tab"], halign=Gtk.Align.START)
        for icon, name, action in (
            ("window-minimize-symbolic", "Minimise", lambda: desktop.minimise(self)),
            ("window-maximize-symbolic", "Maximise or restore", self.maximise),
            ("window-close-symbolic", "Close", lambda: desktop.close_app(self)),
        ):
            control = Gtk.Button(icon_name=icon, tooltip_text=f"{name} {title}", valign=Gtk.Align.CENTER)
            control.connect("clicked", lambda _b, act=action: act())
            tab.append(control)
        grip = Gtk.Box(css_classes=["grip"], halign=Gtk.Align.END, valign=Gtk.Align.END)
        grip.set_cursor_from_name("se-resize")
        body = Gtk.Overlay(child=content, css_classes=["body"], vexpand=True)
        body.add_overlay(grip)
        self.append(tab)
        self.append(body)

        # Offsets are measured from the widget, which moves with the pointer, so each one is a step.
        self._drag(tab, lambda dx, dy: self.place(self.x + dx, self.y + dy))
        self._drag(grip, lambda dx, dy: self.place(w=self.w + dx, h=self.h + dy))
        double = Gtk.GestureClick()
        double.connect("pressed", lambda _g, count, *_: count == 2 and self.maximise())
        tab.add_controller(double)
        press = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        press.connect("pressed", lambda *_: desktop.focus(self))
        self.add_controller(press)

    def _drag(self, handle: Gtk.Widget, step) -> None:
        gesture = Gtk.GestureDrag()
        gesture.connect("drag-update", lambda _g, dx, dy: None if self.full else step(dx, dy))
        handle.add_controller(gesture)

    def maximise(self) -> None:
        """Fill the desktop, or go back to the previous size."""
        self.full = not self.full
        self.place()

    def place(self, x=None, y=None, w=None, h=None) -> None:
        """Move or resize, keeping the window on the desktop."""
        width, height = self.desktop.room
        if self.full:
            spot, size = (0, 0), (width, height)
        else:
            self.w = max(320, min(w or self.w, width))
            self.h = max(220, min(h or self.h, height))
            self.x = max(0, min(self.x if x is None else x, width - self.w))
            self.y = max(0, min(self.y if y is None else y, height - self.h))
            spot, size = (self.x, self.y), (self.w, self.h)
        self.set_size_request(int(size[0]), int(size[1]))
        self.desktop.layer.move(self, *spot)


class Desktop(Gtk.ApplicationWindow):
    """The sample desktop: wallpaper, icons, windows and taskbar."""

    def __init__(self, app: Gtk.Application) -> None:
        """Build the desktop and open the Study space."""
        super().__init__(application=app, title="Axon Workstation sample", css_classes=["desktop"])
        self.set_default_size(1360, 850)
        self.theme, self.dark, self.space = "Studio", False, "Study"
        self.windows: dict[str, Window] = {}
        self.home: dict[str, str] = {}
        self.current: Window | None = None
        self.room = (1360, 790)
        self.store = sample_store()
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.dpi = Gtk.Settings.get_default().get_property("gtk-xft-dpi")
        self.paint()

        desk = Gtk.DrawingArea(css_classes=["desk"], hexpand=True, vexpand=True)
        desk.connect("resize", self._resized)
        self.layer = Gtk.Fixed()
        icons = box(gap=8, css_classes=["desk-icons"])
        for name, icon, target in (
            ("Home", "files", "files"), ("Physics", "files", "files"),
            ("lab-report.pdf", "document", "files"), ("Games", "games", "games"),
        ):  # fmt: skip
            icons.append(self._icon(name, icon, lambda t=target: self.launch(t), 48))
        self.layer.put(icons, 12, 12)
        area = Gtk.Overlay(child=desk, overflow=Gtk.Overflow.HIDDEN)
        area.add_overlay(self.layer)
        self.set_child(box(area, self._bar()))

        keys = Gtk.ShortcutController()
        full = Gtk.CallbackAction.new(lambda *_: self.unfullscreen() if self.is_fullscreen() else self.fullscreen())
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("F11"), full))
        self.add_controller(keys)
        for space, names in SPACES.items():
            self.space = space
            for name in names:
                self.launch(name)
        self.switch("Study")

    def paint(self) -> None:
        """Apply the chosen theme to everything on screen."""
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", self.dark)
        self.css.load_from_string(css_for(self.theme, self.dark))

    def _resized(self, _area: Gtk.DrawingArea, width: int, height: int) -> None:
        self.room = (width, height)
        GLib.idle_add(lambda: [w.place() for w in self.windows.values()] and False)

    def _icon(self, name: str, icon: str, action, size: int) -> Gtk.Button:
        made = Gtk.Button(child=box(picture(icon, size), Gtk.Label(label=name), gap=5), css_classes=["icon"])
        made.connect("clicked", lambda _b: action())
        return made

    # Windows

    def launch(self, app: str) -> None:
        """Open an app, or bring its window back."""
        if app not in self.windows:
            window = self.windows[app] = Window(self, app, getattr(self, f"_{app}")())
            self.home[app] = self.space
            self.layer.put(window, window.x, window.y)
            window.place()
        elif self.home[app] != self.space:
            self.switch(self.home[app])
        self.windows[app].set_visible(True)
        self.focus(self.windows[app])

    def focus(self, window: Window | None) -> None:
        """Raise a window and mark it active."""
        self.current = window
        if window and self.layer.get_last_child() is not window:
            window.insert_after(self.layer, self.layer.get_last_child())
        for other in self.windows.values():
            (other.add_css_class if other is window else other.remove_css_class)("active")
        for app, item in self.items.items():
            item.set_css_classes(
                ["app"]
                + (["running"] if app in self.windows else [])
                + (["current"] if window and app == window.app else [])
            )

    def _next(self) -> None:
        child = self.layer.get_last_child()
        while child and not (isinstance(child, Window) and child.get_visible()):
            child = child.get_prev_sibling()
        self.focus(child)

    def minimise(self, window: Window) -> None:
        """Hide a window until its taskbar button is used."""
        window.set_visible(False)
        self._next()

    def close_app(self, window: Window) -> None:
        """Close a window."""
        del self.windows[window.app]
        self.layer.remove(window)
        self._next()

    def switch(self, space: str) -> None:
        """Show only the windows that belong to a Space."""
        self.space = space
        self.tabs[space].set_active(True)
        for app, window in self.windows.items():
            window.set_visible(self.home[app] == space)
        self._next()

    # Taskbar

    def _bar(self) -> Gtk.Widget:
        spaces = box(across=True, css_classes=["linked"], valign=Gtk.Align.CENTER)
        self.tabs: dict[str, Gtk.ToggleButton] = {}
        for name in SPACES:
            tab = Gtk.ToggleButton(label=name, group=next(iter(self.tabs.values()), None))
            tab.connect("clicked", lambda _t, n=name: self.switch(n))
            self.tabs[name] = tab
            spaces.append(tab)
        apps = box(across=True, gap=4)
        self.items: dict[str, Gtk.Button] = {}
        for app, (title, *_rest) in APPS.items():
            item = Gtk.Button(child=picture(app, 32), tooltip_text=title, css_classes=["app"])
            item.connect("clicked", lambda _b, a=app: self._item(a))
            self.items[app] = item
            apps.append(item)
        tray = box(across=True, gap=12)
        for icon in ("network-wireless-signal-excellent", "audio-volume-high", "battery-full"):
            tray.append(Gtk.Image.new_from_icon_name(f"{icon}-symbolic"))
        self.time = text("", "num", xalign=1, justify=Gtk.Justification.RIGHT)
        tray.append(self.time)
        self._tick()
        GLib.timeout_add_seconds(5, self._tick)
        panel = Gtk.Popover(child=self._look(), has_arrow=False, halign=Gtk.Align.END)
        quick = Gtk.MenuButton(child=tray, popover=panel, direction=Gtk.ArrowType.UP, tooltip_text="Quick settings")
        bar = Gtk.CenterBox(css_classes=["bar"])
        bar.set_start_widget(box(self._start(), spaces, across=True, gap=10))
        bar.set_center_widget(apps)
        bar.set_end_widget(quick)
        return bar

    def _tick(self) -> bool:
        now = datetime.now()
        self.time.set_label(f"{now:%H:%M}\n{now.day} {now:%b}")
        return True

    def _item(self, app: str) -> None:
        window = self.windows.get(app)
        if window and window is self.current:
            self.minimise(window)
        else:
            self.launch(app)

    def _start(self) -> Gtk.Widget:
        grid = Gtk.FlowBox(max_children_per_line=3, min_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE)
        search = Gtk.SearchEntry(placeholder_text="Search apps")
        panel = Gtk.Popover(child=box(search, grid, gap=10), has_arrow=False, halign=Gtk.Align.START)

        def go(app: str) -> None:
            panel.popdown()
            self.launch(app)

        for app, (title, *_rest) in APPS.items():
            grid.append(Gtk.FlowBoxChild(child=self._icon(title, app, lambda a=app: go(a), 40), focusable=False))
        found = lambda: [a for a, (t, *_) in APPS.items() if search.get_text().lower() in t.lower()]  # noqa: E731
        grid.set_filter_func(lambda child: list(APPS)[child.get_index()] in found())
        search.connect("search-changed", lambda _s: grid.invalidate_filter())
        search.connect("activate", lambda _s: found() and go(found()[0]))
        search.connect("stop-search", lambda _s: panel.popdown())
        panel.connect("show", lambda _p: (search.set_text(""), search.grab_focus()))
        return Gtk.MenuButton(
            child=picture("axon-symbolic", 24), popover=panel, direction=Gtk.ArrowType.UP, tooltip_text="Start"
        )

    def _look(self) -> Gtk.Widget:
        """Theme, dark style and text size; shared by quick settings and Settings."""
        row = box(across=True, gap=8)
        for name in THEMES:
            strips = box(*(Gtk.Box(css_classes=[f"{name}-{i}"]) for i in range(3)), across=True)
            swatch = Gtk.ToggleButton(child=strips, css_classes=["swatch"], tooltip_text=f"{name} theme")
            swatch.name = name
            swatch.connect("clicked", lambda s: self._set(theme=s.name))
            row.append(box(swatch, Gtk.Label(label=name), gap=4))
        dark = Gtk.CheckButton(label="Dark style")
        dark.connect("toggled", lambda c: self._set(dark=c.get_active()))
        large = Gtk.CheckButton(label="Large text")
        large.connect("toggled", lambda c: self._set(large=c.get_active()))
        look = box(text("Theme", "h"), row, box(dark, large, across=True, gap=18, margin_top=8), gap=8)

        def sync(*_args) -> None:
            for holder in row:
                holder.get_first_child().set_active(holder.get_first_child().name == self.theme)
            dark.set_active(self.dark)
            large.set_active(Gtk.Settings.get_default().get_property("gtk-xft-dpi") > self.dpi)

        look.connect("map", sync)
        self.looks = [*getattr(self, "looks", []), sync]
        return look

    def _set(self, theme: str | None = None, dark: bool | None = None, large: bool | None = None) -> None:
        if large is not None:
            Gtk.Settings.get_default().set_property("gtk-xft-dpi", int(self.dpi * (1.25 if large else 1)))
        changed = (theme or self.theme, self.dark if dark is None else dark)
        if changed != (self.theme, self.dark):
            self.theme, self.dark = changed
            self.paint()
        for sync in self.looks:
            sync()

    # App contents

    def _today(self) -> Gtk.Widget:
        return Today(self.store)

    def _settings(self) -> Gtk.Widget:
        look = self._look()
        for side in ("start", "end", "top", "bottom"):
            look.set_property(f"margin-{side}", 20)
        return look

    def _files(self) -> Gtk.Widget:
        grid = Gtk.FlowBox(max_children_per_line=8, selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        for name in ("Documents", "Physics", "Code", "Pictures", "lab-report.pdf", "notes.md"):
            item = box(picture("document" if "." in name else "files", 48), Gtk.Label(label=name), gap=5)
            item.set_size_request(104, -1)
            grid.append(Gtk.FlowBoxChild(child=item, margin_top=8, margin_bottom=8))
        return scroller(grid, margin_start=10, margin_end=10, margin_top=6)

    def _terminal(self) -> Gtk.Widget:
        lines = (
            "~/parser $ git status -s\n M src/lexer.py\n M tests/test_lexer.py\n\n"
            "~/parser $ pytest -q\n........................  [100%]\n24 passed in 0.41s\n\n~/parser $ "
        )
        return scroller(text(lines, "screen", "mono", yalign=0, selectable=True, focusable=False))

    def _assistant(self) -> Gtk.Widget:
        reply = text("Ask about your files, your day or this computer.", wrap=True, yalign=0, vexpand=True)
        entry = Gtk.Entry(placeholder_text="Ask Axon", margin_end=22)
        entry.connect("activate", lambda _e: reply.set_label("This sample isn't connected to an AI model."))
        return box(reply, entry, gap=12, margin_start=16, margin_end=16, margin_top=16, margin_bottom=16)

    def _games(self) -> Gtk.Widget:
        rows = box(css_classes=["rows"])
        note = text("", "dim")
        for name, played in (("SuperTuxKart", "Yesterday"), ("0 A.D.", "Sunday"), ("Luanti", "Not played yet")):
            play = button("Play", lambda n=name: note.set_label(f"This sample can't start {n}."), "go")
            rows.append(box(box(text(name), text(played, "dim"), gap=2, hexpand=True), play, across=True))
        page = box(text("Your games", "h"), scroller(rows), note, gap=8)
        for side in ("start", "end", "top", "bottom"):
            page.set_property(f"margin-{side}", 18)
        return page


def main() -> int:
    """Run the sample, or the contrast check with ``--check``."""
    check()
    if "--check" in sys.argv:
        print("contrast ok")  # noqa: T201
        return 0
    app = Gtk.Application(application_id="org.axonos.WorkstationSample", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", lambda a: Desktop(a).present())
    return app.run(None)


if __name__ == "__main__":
    sys.exit(main())
