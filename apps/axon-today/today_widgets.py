"""Small widgets and helpers shared by the pages of Axon Today."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk
from life_store import AREAS, MAX_TEXT

try:
    from i18n import N_, _
except ImportError:

    def _(text: str) -> str:  # type: ignore[no-redef]
        return text

    N_ = _

AREA_NAMES = {
    "study": N_("Study"),
    "work": N_("Work"),
    "health": N_("Health"),
    "people": N_("People"),
    "play": N_("Play"),
    "rest": N_("Rest"),
}

PRIORITY_NAMES = (N_("High priority"), N_("Normal priority"), N_("Low priority"))


# Pure helpers ---------------------------------------------------------------


def day_name(day: date, today: date) -> str:
    """Today, Tomorrow, Yesterday, a weekday within the week, or the date."""
    away = (day - today).days
    if away in (-1, 0, 1):
        return {-1: _("Yesterday"), 0: _("Today"), 1: _("Tomorrow")}[away]
    if 1 < away < 7:
        return day.strftime("%A")
    return day.strftime("%-d %B" if day.year == today.year else "%-d %B %Y")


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


def area_choice(area: str = "") -> Gtk.DropDown:
    """A menu of life areas; the first entry means none."""
    names = [_("No area"), *(_(AREA_NAMES[a]) for a in AREAS)]
    return choice(_("Area"), names, AREAS.index(area) + 1 if area else 0)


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


def page_box(title: str, *children: Gtk.Widget, extra: Gtk.Widget | None = None) -> Gtk.Box:
    """A page with a heading; *extra* sits at the end of the heading's line."""
    heading = box(text(title, "title-4", hexpand=True), across=True)
    if extra:
        heading.append(extra)
    return box(
        heading,
        *children,
        gap=10,
        margin_top=14,
        margin_bottom=16,
        margin_start=18,
        margin_end=18,
        hexpand=True,
    )


def entry(name: str, value: str = "", **props: Any) -> Gtk.Entry:
    """A text field; *name* is its placeholder and its name for screen readers."""
    made = Gtk.Entry(placeholder_text=name, text=value, max_length=MAX_TEXT, **props)
    set_name(made, name)
    return made


def choice(name: str, labels: list[str], selected: int = 0) -> Gtk.DropDown:
    """A menu of *labels*."""
    made = Gtk.DropDown.new_from_strings(labels)
    made.set_tooltip_text(name)
    set_name(made, name)
    made.set_selected(selected)
    return made


def time_choice(name: str, quarter: int) -> Gtk.DropDown:
    """A menu of the day's quarter hours; the index times 15 is the minute of the day."""
    return choice(name, [f"{m // 60:02}:{m % 60:02}" for m in range(0, 24 * 60, 15)], quarter)


def priority_choice(priority: int = 2) -> Gtk.DropDown:
    """A menu of priorities; the index plus 1 is the stored value."""
    return choice(_("Priority"), [_(name) for name in PRIORITY_NAMES], priority - 1)


def meter(name: str, percent: int, **props: Any) -> Gtk.LevelBar:
    """A bar that is *percent* full. Always shown next to the number in words."""
    made = Gtk.LevelBar(
        max_value=100, value=percent, valign=Gtk.Align.CENTER, css_classes=["meter"], **props
    )
    for offset in ("low", "high", "full"):
        made.remove_offset_value(offset)
    set_name(made, f"{name}: {percent}%")
    return made


def area_chip(area: str) -> Gtk.Label:
    """The name of an area on its colour."""
    return text(_(AREA_NAMES[area]), "chip", f"area-{area}", valign=Gtk.Align.CENTER)


def duration(minutes: int) -> str:
    """Minutes as ``45 min`` or ``2 h 5 min``."""
    hours, left = divmod(minutes, 60)
    if not hours:
        return _("{m} min").format(m=left)
    return _("{h} h {m} min").format(h=hours, m=left) if left else _("{h} h").format(h=hours)


def form(
    parent: Gtk.Widget,
    title: str,
    action: str,
    save: Callable[[], bool],
    first: Gtk.Entry,
    *others: Gtk.Widget,
) -> Adw.Dialog:
    """Open a dialog that closes when *save* returns True. It needs *first* to be filled in."""
    dialog = Adw.Dialog(title=title, content_width=380)

    def try_save(*_a: Any) -> None:
        if not first.get_text().strip():
            first.grab_focus()
        elif save():
            dialog.close()

    first.connect("activate", try_save)
    bar = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
    bar.pack_start(button(_("Cancel"), dialog.close))
    bar.pack_end(button(action, try_save, "suggested-action"))
    view = Adw.ToolbarView(
        content=box(
            first, *others, gap=12, margin_top=8, margin_bottom=18, margin_start=18, margin_end=18
        )
    )
    view.add_top_bar(bar)
    dialog.set_child(view)
    dialog.set_focus(first)
    dialog.present(parent)
    return dialog
