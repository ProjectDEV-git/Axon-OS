#!/usr/bin/env python3
"""Working sample of the Keycaps look for the Axon desktop.

Run ``python3 prototypes/keycaps/desktop.py`` (F11 for full screen). Every app is a key and a
theme is a keycap set. It is a design sample and does not ship: Today uses the real life store
on a temporary database, while Files, Terminal, Games and the assistant hold sample content.
"""

import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "services"))
from life_store import AREAS, LifeStore

INK, PAPER = "#17181C", "#FFFFFF"
# Letter keys, modifier keys, accent key, second accent, desktop
THEMES = {
    "Classic": ("#EDE6D6", "#3A3F4A", "#C9452A", "#2F7F86", "#9DB0AD"),
    "Harbour": ("#E4E9EF", "#22304F", "#F2C14E", "#4A6CAB", "#3F5878"),
    "Blossom": ("#F7E4E8", "#7D4A5C", "#C2476B", "#C3A5D6", "#E3B7C1"),
    "Matcha": ("#EFF1E0", "#46583A", "#A9C25D", "#B65F2A", "#A9B892"),
    "Espresso": ("#EBE0D0", "#4A3428", "#D79A55", "#5E7C74", "#6B5445"),
    "Polar": ("#F3F5F7", "#5A6875", "#1F6FB2", "#E8796C", "#B9C8D4"),
    "Grape": ("#E9E3F5", "#3D2F5E", "#F2A154", "#7652C4", "#54457C"),
    "Sunset": ("#FBE3CB", "#5A3A5E", "#F08A52", "#E3B23C", "#7A4668"),
    "Mono": ("#EFEFEC", "#2E2E2E", "#FFD400", "#8E8E8E", "#C4C4C0"),
    "Arcade": ("#34363E", "#1F2025", "#7FD1AE", "#F283AA", "#2B2D35"),
    "Phosphor": ("#2B3A32", "#18211C", "#6BE38C", "#E3C14A", "#1F2B25"),
    "Lava": ("#3B3231", "#221C1C", "#FF8A5C", "#F2C14E", "#4A2C2A"),
}
CAPS = {
    "files": "base", "assistant": "base", "document": "base",
    "terminal": "mod", "settings": "mod", "today": "accent", "games": "extra",
}  # fmt: skip
# Key edge, top face and window corner radius, height of the front edge, inset of the top face
SHAPES = {
    "Sculpted": (9, 6, 10, 7, 4), "Low": (7, 6, 8, 3, 1), "Round": (30, 30, 16, 5, 3), "Block": (3, 2, 3, 6, 3),
}  # fmt: skip
CHOICES = (
    ("Key shape", "keys", tuple(SHAPES)),
    ("Taskbar", "bar", ("Full", "Floating", "Side")),
    ("Wallpaper", "wall", ("Keyboard", "Row", "Plain")),
)
APPS = {
    "today": ("Today", 150, 60, 800, 580),
    "files": ("Files", 760, 30, 520, 340),
    "terminal": ("Terminal", 170, 50, 620, 380),
    "assistant": ("Assistant", 740, 200, 440, 380),
    "games": ("Games", 160, 60, 640, 380),
    "settings": ("Settings", 480, 30, 520, 660),
}
SPACES = {"Study": ("files", "today"), "Code": ("assistant", "terminal"), "Play": ("games",)}


def light(colour: str) -> float:
    """Return the WCAG relative luminance of a hex colour."""
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """Return the WCAG contrast ratio between two hex colours."""
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def mix(a: str, b: str, amount: float) -> str:
    """Return ``a`` moved towards ``b`` by ``amount`` (0 to 1)."""
    pairs = ((int(a[i : i + 2], 16), int(b[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * amount):02X}" for x, y in pairs)


def on(colour: str) -> str:
    """Return the ink that reads best on a colour."""
    return max((INK, PAPER), key=lambda ink: contrast(ink, colour))


def palette(theme: str, dark: bool) -> dict[str, str]:
    """Return every named colour for one keycap set in its light or dark style."""
    base, mod, accent, extra, desk = THEMES[theme]
    if dark and light(desk) > 0.05:
        desk = mix(desk, "#0E0F12", 0.68)
    p = {"base": base, "mod": mod, "accent": accent, "extra": extra, "desk": desk}
    if dark:
        win = mix(mod, "#16171B", 0.62)
        p |= {"win": win, "side": mix(win, "#000000", 0.22), "head": mix(win, PAPER, 0.09), "fg": "#F1EFEA"}
    else:
        paper = base if light(base) > 0.4 else mix(base, PAPER, 0.88)
        p |= {"win": mix(paper, PAPER, 0.5), "side": paper, "head": mix(paper, mod, 0.12), "fg": INK}
    p |= {
        "dim": mix(p["fg"], p["win"], 0.3), "line": mix(p["win"], p["fg"], 0.18), "field": mix(p["win"], p["fg"], 0.6),
        "focus": accent if contrast(accent, p["win"]) >= 3 else p["fg"],
        # The keyboard case: darker than the modifier keys, unless those are already near black
        "bar": mix(mod, "#0E0F12", 0.5) if light(mod) > 0.03 else mix(mod, PAPER, 0.17),
        "desk_top": mix(desk, PAPER, 0.12), "desk_skirt": mix(desk, "#000000", 0.07),
        "study": extra, "work": mix(mod, PAPER, 0.17) if dark else mod, "play": accent,
        "health": mix(extra, PAPER, 0.6), "people": mix(accent, PAPER, 0.6), "rest": mix(mod, PAPER, 0.17),
    }  # fmt: skip
    p["bar_fg"] = "#F1EFEA"
    for name in ("base", "mod", "accent", "extra", "desk", "head", *AREAS):
        p[f"on_{name}"] = on(p[name])
    for name in ("base", "mod", "accent", "extra", "head", *AREAS):
        p.setdefault(f"{name}_skirt", mix(p[name], "#000000", 0.24))
    return p


def check() -> None:
    """Fail if any theme has text, symbols or field outlines below WCAG AA."""
    faults = []
    for theme in THEMES:
        for dark in (False, True):
            p = palette(theme, dark)
            pairs = [("fg", "win"), ("fg", "side"), ("fg", "head"), ("dim", "win"), ("bar_fg", "bar")]
            pairs += [(f"on_{n}", n) for n in ("base", "mod", "accent", "extra", *AREAS)]
            pairs += [("on_desk", n) for n in ("desk", "desk_top", "desk_skirt")]
            for ink, ground in pairs:
                if (ratio := contrast(p[ink], p[ground])) < 4.5:
                    faults.append(f"{theme} dark={dark}: {ink} on {ground} is {ratio:.2f}")
            for ink in ("field", "focus"):
                if (ratio := contrast(p[ink], p["win"])) < 3:
                    faults.append(f"{theme} dark={dark}: {ink} outline is {ratio:.2f}")
    if faults:
        raise SystemExit("\n".join(faults))


CSS = """
window.desktop, popover, tooltip { font-family: "Inter", "Adwaita Sans", sans-serif; font-size: 10.5pt; color: @fg; }
.mono { font-family: "Adwaita Mono", "DejaVu Sans Mono", monospace; font-size: 10pt; }
.dim { color: @dim; font-size: 9pt; }
.h { font-weight: 600; font-size: 12.5pt; }
.timer { font-weight: 700; font-size: 40pt; font-feature-settings: "tnum"; }
.num { font-feature-settings: "tnum"; }
.done { color: @dim; text-decoration: line-through; }

/* A key: a darker body with a visible front edge, and a lighter top face with the printed symbol */
.key { border-radius: EDGEpx; padding: 2px INSETpx FRONTpx; margin-bottom: 0; transition: margin 90ms ease-out, padding 90ms ease-out; }
.key > .top { border-radius: FACEpx; min-width: 38px; min-height: 38px; }
.key > .top > image { margin: 8px; }
button:active > box > .key, .current .key { margin-top: DROPpx; padding-bottom: 1px; }

button { background: @head; color: @fg; border: none; border-radius: EDGEpx; box-shadow: inset 0 -3px @head_skirt;
  padding: 5px 13px 8px; min-height: 22px; font-weight: 500; text-shadow: none; transition: background-color 90ms ease-out; }
button:hover { background: mix(@head, @fg, 0.08); }
button:active, button:checked { padding: 7px 13px 6px; box-shadow: inset 0 -1px @head_skirt; }
button:checked, button.go { background: @accent; color: @on_accent; }
button:checked { box-shadow: inset 0 -1px @accent_skirt; }
button.go { box-shadow: inset 0 -3px @accent_skirt; font-weight: 600; }
button.go:hover { background: mix(@accent, white, 0.12); }
button.go:active { box-shadow: inset 0 -1px @accent_skirt; }
button:disabled { opacity: 0.5; }
*:focus-visible { outline: 2px solid @focus; outline-offset: 1px; }
entry { background: @win; color: @fg; border: 1px solid @field; border-radius: FACEpx; box-shadow: none; outline: none;
  padding: 6px 12px; caret-color: @focus; }
entry:focus-within { outline: 2px solid @focus; outline-offset: -1px; }
entry > text > placeholder { color: @dim; }
selection { background: @accent; color: @on_accent; }
check { background: @win; border: 2px solid @field; border-radius: 4px; box-shadow: none; min-width: 14px; min-height: 14px; }
check:checked { background: @accent; border-color: @accent; color: @on_accent; }
separator { background: @line; }
scrolledwindow, list, stack, flowbox, viewport { background: none; }

.win { border-radius: WINpx; box-shadow: 0 0 0 1px alpha(black, 0.22), 0 10px 26px alpha(black, 0.26);
  animation: open 140ms cubic-bezier(0.23, 1, 0.32, 1); }
@keyframes open { from { opacity: 0; transform: scale(0.98); } }
.tab { background: @win; color: @dim; border-radius: WINpx WINpx 0 0; padding: 0 6px 0 16px; min-height: 38px;
  border-bottom: 1px solid @line; }
.active .tab { background: @head; color: @fg; font-weight: 600; border-bottom-color: @head; }
.tab button { background: none; box-shadow: none; color: inherit; padding: 0; min-width: 30px; min-height: 28px; }
.tab button:hover { background: alpha(currentColor, 0.12); }
.tab button:active { background: alpha(currentColor, 0.22); }
.body { background: @win; border-radius: 0 0 WINpx WINpx; }
.side { background: @side; padding: 10px 8px; }
.side row { padding: 7px 10px; border-radius: FACEpx; margin-bottom: 3px; }
.side row:hover { background: alpha(@fg, 0.07); }
.side row:selected { background: @accent; color: @on_accent; box-shadow: inset 0 -3px @accent_skirt; font-weight: 600; }
.rows > row, .rows > box { border-bottom: 1px solid @line; padding: 9px 2px; }
.rows > row:hover { background: none; }
.screen { background: #1C1E25; color: #EDE9E0; padding: 14px; }
.grip { min-width: 12px; min-height: 12px; border-right: 2px solid @dim; border-bottom: 2px solid @dim; margin: 6px;
  border-radius: 0 0 4px 0; }

.bar { background: @bar; color: @bar_fg; padding: 5px 12px; }
.bar.side { padding: 12px 6px; }
.bar.floating { margin: 0 12px 12px; border-radius: calc(WINpx + 6px); box-shadow: 0 8px 22px alpha(black, 0.3); }
.bar button { background: none; box-shadow: none; color: @bar_fg; }
.bar button:hover { background: alpha(@bar_fg, 0.12); }
.bar button:checked { background: @accent; color: @on_accent; box-shadow: inset 0 -2px @accent_skirt; }
.bar button:focus-visible { outline-color: @bar_fg; }
.bar .app { padding: 3px 5px; }
.light { min-width: 14px; min-height: 3px; border-radius: 2px; }
.running .light { background: alpha(@bar_fg, 0.55); }
.current .light { background: @accent; min-width: 22px; }

.icon, .bar popover .icon { background: none; box-shadow: none; padding: 6px 4px; min-width: 92px; font-weight: 500; color: @fg; }
.desk-icons .icon { color: @on_desk; }
.icon:hover { background: alpha(currentColor, 0.1); }
popover > contents { background: @win; color: @fg; border: 1px solid @line; border-radius: WINpx; padding: 16px;
  box-shadow: 0 10px 26px alpha(black, 0.26); }
tooltip { background: @fg; color: @win; border-radius: FACEpx; }
.swatch, .bar popover .swatch { padding: 9px 10px 11px; border-radius: 8px; box-shadow: none; }
.swatch:checked, .bar popover .swatch:checked { padding: 9px 10px 11px; box-shadow: 0 0 0 2px @win, 0 0 0 4px @fg; }
.mini { min-width: 14px; min-height: 13px; border-radius: 3px; }
.chip { font-size: 9pt; font-weight: 500; padding: 2px 8px 3px; border-radius: 5px; }
.event { border-radius: 6px; padding: 5px 10px; font-weight: 600; }
.now { background: @focus; }
.day { padding: 0 0 3px; min-width: 28px; min-height: 27px; }
.day:checked, .day:active { padding: 2px 0 1px; }
"""


def css_for(theme: str, dark: bool, keys: str) -> str:
    """Return the stylesheet for a keycap set and key shape, colours first."""
    p = palette(theme, dark)
    edge, face, win, front, inset = SHAPES[keys]
    css = CSS
    for name, size in {
        "EDGE": edge, "FACE": face, "WIN": win, "FRONT": front, "INSET": inset, "DROP": front - 1,
    }.items():  # fmt: skip
        css = css.replace(f"{name}px", f"{size}px")
    colours = "".join(f"@define-color {k} {v};\n" for k, v in p.items())
    for name in ("base", "mod", "accent", "extra"):
        css += f".cap-{name} {{ background: @{name}_skirt; color: @on_{name}; }} .cap-{name} > .top {{ background: @{name}; }}\n"
    for name in AREAS:
        css += f".area-{name} {{ background: @{name}; color: @on_{name}; }}\n"
        css += f".event.area-{name} {{ box-shadow: inset 0 -3px @{name}_skirt; }}\n"
    for name, row in THEMES.items():
        css += f".{name}-desk, .{name}-desk:hover, .{name}-desk:checked, "
        css += f".bar popover .{name}-desk, .bar popover .{name}-desk:checked {{ background: {row[4]}; }}\n"
        for i, colour in enumerate(row[:4]):
            css += f".{name}-{i} {{ background: {colour}; box-shadow: 0 3px {mix(colour, '#000000', 0.3)}; }}\n"
    return colours + css


def picture(name: str, size: int) -> Gtk.Image:
    """Return one of the sample's own icons."""
    image = Gtk.Image.new_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(str(HERE / "icons" / f"{name}-symbolic.svg"))))
    image.set_pixel_size(size)
    return image


def key(name: str, size: int) -> Gtk.Widget:
    """Return an app or file drawn as a keycap with a printed symbol."""
    top = box(picture(name, size), css_classes=["top"])
    return box(top, css_classes=["key", f"cap-{CAPS[name]}"], halign=Gtk.Align.CENTER, valign=Gtk.Align.START)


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
        tab = box(text(title, hexpand=True), across=True, css_classes=["tab"])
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
        body = Gtk.Overlay(child=content, css_classes=["body"], vexpand=True, overflow=Gtk.Overflow.HIDDEN)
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


class Wallpaper(Gtk.Widget):
    """A keyboard, a single row of the set's keys, or a plain colour."""

    def __init__(self, desktop: "Desktop") -> None:
        """Remember whose theme to draw."""
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.desktop = desktop

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        """Draw the wallpaper with the current theme's colours."""
        p, width, height = self.desktop.colours, self.get_width(), self.get_height()
        room, floor = self.desktop.room

        def block(colour: str, x: float, y: float, w: float, h: float, radius: float) -> None:
            shape = Gsk.RoundedRect()
            shape.init_from_rect(Graphene.Rect().init(x, y, w, h), radius)
            rgba = Gdk.RGBA()
            rgba.parse(colour)
            snapshot.push_rounded_clip(shape)
            snapshot.append_color(rgba, shape.bounds)
            snapshot.pop()

        def cap(face: str, skirt: str, x: float, y: float, w: float, h: float) -> None:
            radius = {"Round": h / 2, "Block": 4, "Low": 10}.get(self.desktop.look["keys"], 16)
            block(skirt, x, y, w, h, radius)
            block(face, x + w * 0.07, y + h * 0.04, w * 0.86, h * 0.8, radius * 0.8)

        block(p["desk"], 0, 0, width, height, 0)
        if self.desktop.look["wall"] == "Keyboard":
            for line in range(int(height / 150) + 1):
                for n in range(-1, int(width / 150) + 1):
                    cap(p["desk_top"], p["desk_skirt"], n * 150 + (line * 45) % 150, line * 150 + 8, 138, 138)
        elif self.desktop.look["wall"] == "Row":
            size = room / 6
            left = width - room if self.desktop.look["bar"] == "Side" else 0
            for n, name in enumerate(("base", "accent", "base", "extra", "base", "mod")):
                cap(p[name], p[f"{name}_skirt"], left + n * size + 8, floor - size * 0.95, size - 16, size - 16)


class Desktop(Gtk.ApplicationWindow):
    """The sample desktop: wallpaper, icons, windows and taskbar."""

    def __init__(self, app: Gtk.Application) -> None:
        """Build the desktop and open the Study space."""
        super().__init__(application=app, title="Axon Keycaps sample", css_classes=["desktop"])
        self.set_default_size(1360, 850)
        self.look = {"theme": "Classic", "dark": False, "keys": "Sculpted", "bar": "Full", "wall": "Keyboard"}
        self.space = "Study"
        self.windows: dict[str, Window] = {}
        self.home: dict[str, str] = {}
        self.current: Window | None = None
        self.room = (1360, 790)
        self.store = sample_store()
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.dpi = Gtk.Settings.get_default().get_property("gtk-xft-dpi")
        self.wall = Wallpaper(self)
        self.looks: list = []
        self.bar = None
        self.paint()

        desk = Gtk.DrawingArea(hexpand=True, vexpand=True)
        desk.connect("resize", self._resized)
        self.layer = Gtk.Fixed()
        icons = box(gap=8, css_classes=["desk-icons"])
        for name, icon, target in (
            ("Home", "files", "files"), ("Physics", "files", "files"),
            ("lab-report.pdf", "document", "files"), ("Games", "games", "games"),
        ):  # fmt: skip
            icons.append(self._icon(name, icon, lambda t=target: self.launch(t), 24))
        self.layer.put(icons, 12, 12)
        area = Gtk.Overlay(child=desk, overflow=Gtk.Overflow.HIDDEN)
        area.add_overlay(self.layer)
        self.root = box(area)
        whole = Gtk.Overlay(child=self.wall)
        whole.add_overlay(self.root)
        self.set_child(whole)
        self._place_bar()

        keys = Gtk.ShortcutController()
        full = Gtk.CallbackAction.new(lambda *_: self.unfullscreen() if self.is_fullscreen() else self.fullscreen())
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("F11"), full))
        self.add_controller(keys)
        GLib.timeout_add_seconds(5, self._tick)
        for space, names in SPACES.items():
            self.space = space
            for name in names:
                self.launch(name)
        self.switch("Study")

    def paint(self) -> None:
        """Apply the chosen theme to everything on screen."""
        self.colours = palette(self.look["theme"], self.look["dark"])
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", self.look["dark"])
        self.css.load_from_string(css_for(**{k: self.look[k] for k in ("theme", "dark", "keys")}))
        self.wall.queue_draw()

    def _resized(self, _area: Gtk.DrawingArea, width: int, height: int) -> None:
        self.room = (width, height)
        self.wall.queue_draw()
        GLib.idle_add(lambda: [w.place() for w in self.windows.values()] and False)

    def _icon(self, name: str, icon: str, action, size: int) -> Gtk.Button:
        made = Gtk.Button(child=box(key(icon, size), Gtk.Label(label=name), gap=5), css_classes=["icon"])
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

    def _place_bar(self) -> None:
        """Build the taskbar for the chosen position and swap it in."""
        side = self.look["bar"] == "Side"
        if self.bar:
            self.root.remove(self.bar)
        self.bar = self._bar(not side)
        self.root.set_orientation(Gtk.Orientation.HORIZONTAL if side else Gtk.Orientation.VERTICAL)
        (self.root.prepend if side else self.root.append)(self.bar)
        self.tabs[self.space].set_active(True)
        self.focus(self.current)

    def _bar(self, flat: bool) -> Gtk.Widget:
        up = Gtk.ArrowType.UP if flat else Gtk.ArrowType.RIGHT
        spaces = box(across=flat, gap=4, valign=Gtk.Align.CENTER)
        self.tabs: dict[str, Gtk.ToggleButton] = {}
        for name in SPACES:
            tab = Gtk.ToggleButton(label=name, group=next(iter(self.tabs.values()), None))
            tab.connect("clicked", lambda _t, n=name: self.switch(n))
            self.tabs[name] = tab
            spaces.append(tab)
        apps = box(across=flat, gap=2)
        self.items: dict[str, Gtk.Button] = {}
        for app, (title, *_rest) in APPS.items():
            light = Gtk.Box(css_classes=["light"], halign=Gtk.Align.CENTER)
            item = Gtk.Button(child=box(key(app, 22), light, gap=3), tooltip_text=title, css_classes=["app"])
            item.connect("clicked", lambda _b, a=app: self._item(a))
            self.items[app] = item
            apps.append(item)
        tray = box(across=flat, gap=12)
        for icon in ("network-wireless-signal-excellent", "audio-volume-high", "battery-full"):
            tray.append(Gtk.Image.new_from_icon_name(f"{icon}-symbolic"))
        self.time = text("", "num", xalign=1 if flat else 0.5, justify=Gtk.Justification.RIGHT if flat else Gtk.Justification.CENTER)
        tray.append(self.time)
        self._tick()
        panel = Gtk.Popover(child=self._look(), has_arrow=False)
        panel.set_property("halign" if flat else "valign", Gtk.Align.END)
        quick = Gtk.MenuButton(child=tray, popover=panel, direction=up, tooltip_text="Quick settings")
        bar = Gtk.CenterBox(css_classes=["bar", self.look["bar"].lower()])
        bar.set_orientation(Gtk.Orientation.HORIZONTAL if flat else Gtk.Orientation.VERTICAL)
        bar.set_start_widget(box(self._start(flat, up), spaces, across=flat, gap=10))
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

    def _start(self, flat: bool, up: Gtk.ArrowType) -> Gtk.Widget:
        grid = Gtk.FlowBox(max_children_per_line=3, min_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE)
        search = Gtk.SearchEntry(placeholder_text="Search apps")
        panel = Gtk.Popover(child=box(search, grid, gap=10), has_arrow=False)
        panel.set_property("halign" if flat else "valign", Gtk.Align.START)

        def go(app: str) -> None:
            panel.popdown()
            self.launch(app)

        for app, (title, *_rest) in APPS.items():
            grid.append(Gtk.FlowBoxChild(child=self._icon(title, app, lambda a=app: go(a), 24), focusable=False))
        found = lambda: [a for a, (t, *_) in APPS.items() if search.get_text().lower() in t.lower()]  # noqa: E731
        grid.set_filter_func(lambda child: list(APPS)[child.get_index()] in found())
        search.connect("search-changed", lambda _s: grid.invalidate_filter())
        search.connect("activate", lambda _s: found() and go(found()[0]))
        search.connect("stop-search", lambda _s: panel.popdown())
        panel.connect("show", lambda _p: (search.set_text(""), search.grab_focus()))
        return Gtk.MenuButton(
            child=picture("axon", 26), popover=panel, direction=up, tooltip_text="Start"
        )

    def _look(self, more: bool = False) -> Gtk.Widget:
        """Theme, dark style and text size; Settings also offers the key shape, taskbar and wallpaper."""
        grid = Gtk.Grid(row_spacing=10, column_spacing=10)
        picks: list[tuple[str, str, Gtk.ToggleButton]] = []

        def pick(field: str, value: str, made: Gtk.ToggleButton) -> Gtk.ToggleButton:
            # Clicking the current choice must not switch it off, so sync() sets the state afterwards.
            made.connect("clicked", lambda _b: self._set(**{field: value}))
            picks.append((field, value, made))
            return made

        for n, name in enumerate(THEMES):
            caps = box(*(Gtk.Box(css_classes=["mini", f"{name}-{i}"]) for i in range(4)), across=True, gap=3)
            swatch = Gtk.ToggleButton(child=caps, css_classes=["swatch", f"{name}-desk"], tooltip_text=f"{name} theme")
            grid.attach(box(pick("theme", name, swatch), Gtk.Label(label=name), gap=4), n % 4, n // 4, 1, 1)
        dark = Gtk.CheckButton(label="Dark style")
        dark.connect("toggled", lambda c: self._set(dark=c.get_active()))
        large = Gtk.CheckButton(label="Large text")
        large.connect("toggled", lambda c: self._set(large=c.get_active()))
        look = box(text("Theme", "h"), grid, box(dark, large, across=True, gap=18, margin_top=6), gap=8)
        if more:
            for title, field, options in CHOICES:
                row = box(across=True, gap=6)
                for value in options:
                    row.append(pick(field, value, Gtk.ToggleButton(label=value)))
                look.append(text(title, "h", margin_top=12))
                look.append(row)

        def sync(*_args) -> bool:
            for field, value, made in picks:
                made.set_active(self.look[field] == value)
            dark.set_active(self.look["dark"])
            large.set_active(Gtk.Settings.get_default().get_property("gtk-xft-dpi") > self.dpi)
            return look.get_root() is not None

        look.connect("map", sync)
        self.looks.append(sync)
        return look

    def _set(self, large: bool | None = None, **change) -> None:
        if large is not None:
            Gtk.Settings.get_default().set_property("gtk-xft-dpi", int(self.dpi * (1.25 if large else 1)))
        new = {**self.look, **change}
        if new != self.look:
            moved = new["bar"] != self.look["bar"]
            self.look = new
            self.paint()
            if moved:
                self._place_bar()
        self.looks = [sync for sync in self.looks if sync()]

    # App contents

    def _today(self) -> Gtk.Widget:
        return Today(self.store)

    def _settings(self) -> Gtk.Widget:
        look = self._look(more=True)
        for side in ("start", "end", "top", "bottom"):
            look.set_property(f"margin-{side}", 20)
        return scroller(look)

    def _files(self) -> Gtk.Widget:
        grid = Gtk.FlowBox(max_children_per_line=8, selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        for name in ("Documents", "Physics", "Code", "Pictures", "lab-report.pdf", "notes.md"):
            item = box(key("document" if "." in name else "files", 24), Gtk.Label(label=name), gap=5)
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
    app = Gtk.Application(application_id="org.axonos.KeycapsSample", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", lambda a: Desktop(a).present())
    return app.run(None)


if __name__ == "__main__":
    sys.exit(main())
