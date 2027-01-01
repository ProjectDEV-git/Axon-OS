"""Preferences window for Axon Settings.

Holds the switches that don't fit the natural-language assistant: how
Spaces move new windows, and the per-app rules the user has saved from
the "Always do this" / "Never move this app" notifications.
"""

from __future__ import annotations

import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

# Shared GTK helpers live in apps/shared next to every app
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from axon_gtk_utils import close_on_escape, fit_default_size, install_axon_style

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shell_settings import describe_rule, load_shell_settings

# services/ is beside apps/ (source tree, .deb) or inside the install dir.
for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services").is_dir():
        sys.path.insert(0, str(_base / "services"))
        sys.path.insert(0, str(_base / "services" / "axon-gaming"))
        break
import command_approvals
import context_settings
import gaming_settings
import spaces
from constants import AXON_CONFIG_DIR
from i18n import N_, _
from keycap_picker import KeycapPicker, keycaps_name

KEY_SHAPES: list[tuple[str, str]] = [
    ("sculpted", N_("Sculpted")),
    ("low", N_("Low")),
    ("round", N_("Round")),
    ("block", N_("Block")),
]
TASKBAR_STYLES: list[tuple[str, str]] = [
    ("full", N_("Full width")),
    ("floating", N_("Floating")),
    ("side", N_("Left side")),
]


class PreferencesWindow(Adw.ApplicationWindow):
    """Axon preferences: Spaces (and, later, privacy and command approvals)."""

    def __init__(
        self,
        shell_settings: Gio.Settings | None = None,
        context_path: Path | None = None,
        approvals_path: Path | None = None,
        gaming_path: Path | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)
        install_axon_style(self.get_display())
        self.set_title(_("Axon Preferences"))
        fit_default_size(self, 560, 620)
        self._shell = shell_settings if shell_settings is not None else load_shell_settings()
        self._context_path = context_path or context_settings.CONFIG_PATH
        self._approvals_path = approvals_path or command_approvals.APPROVALS_PATH
        self._gaming_path = gaming_path or AXON_CONFIG_DIR / "gaming.json"

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_content(toolbar)

        close_on_escape(self)
        self._page = Adw.PreferencesPage()
        toolbar.set_content(self._page)
        self._page.add(self._build_privacy_group())
        self._page.add(self._build_search_group())
        self._page.add(self._build_approvals_group())
        self._page.add(self._build_gaming_group())
        self._page.add(self._build_spaces_group())
        self._page.add(self._build_appearance_group())

    # -- Privacy: what context the AI receives ------------------------------

    _CONTEXT_ROWS = (  # (settings field, title, subtitle)
        ("share_active_app", "Active app", "The focused window's title and the current Space"),
        ("share_open_files", "Open files", "Names of files open in editors"),
        ("share_terminal_history", "Terminal history", "Recent commands and the last error"),
        ("share_clipboard", "Clipboard", "Recent clipboard entries"),
    )

    def _build_privacy_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title=_("Context sent to the AI"),
            description=_(
                "Desktop context helps answers fit what you are doing. With a cloud "
                "model it leaves this computer, and Axon asks before the first time."
            ),
        )
        settings = context_settings.load_settings(self._context_path)
        self._context_master = Adw.SwitchRow(title=_("Send desktop context"))
        self._context_master.set_active(settings.share_context)
        group.add(self._context_master)
        self._context_switches: dict[str, Adw.SwitchRow] = {}
        for field, title, subtitle in self._CONTEXT_ROWS:
            row = Adw.SwitchRow(title=title, subtitle=subtitle)
            row.set_active(bool(getattr(settings, field)))
            row.set_sensitive(settings.share_context)
            row.connect("notify::active", self._on_context_changed)
            group.add(row)
            self._context_switches[field] = row
        self._context_master.connect("notify::active", self._on_context_changed)
        return group

    def _on_context_changed(self, *_args: object) -> None:
        master = self._context_master.get_active()
        for row in self._context_switches.values():
            row.set_sensitive(master)
        values = {f: row.get_active() for f, row in self._context_switches.items()}
        try:
            context_settings.save_settings(
                context_settings.ContextSettings(share_context=master, **values),
                self._context_path,
            )
        except OSError:
            pass  # read-only home: the switches still show the choice

    # -- Search: which folders are indexed -----------------------------------

    def _build_search_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title=_("File search"),
            description=_("Axon reads these files on this computer so you can search inside them."),
        )
        self._downloads_row = Adw.SwitchRow(
            title=_("Search inside Downloads"),
            subtitle=_("Turning this off removes Downloads from the search index"),
        )
        self._downloads_row.set_active(
            context_settings.switch_on("index_downloads", self._context_path, default=False)
        )
        self._downloads_row.connect("notify::active", self._on_downloads_changed)
        group.add(self._downloads_row)
        return group

    def _on_downloads_changed(self, row: Adw.SwitchRow, *_args: object) -> None:
        try:
            context_settings.set_switch("index_downloads", row.get_active(), self._context_path)
        except OSError:
            return
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call(
                "org.axonos.Search",
                "/org/axonos/Search",
                "org.axonos.Search",
                "Reindex",
                None,
                None,
                Gio.DBusCallFlags.NO_AUTO_START,
                3000,
                None,
                None,
            )
        except GLib.Error:
            return

    # -- Gaming: what Axon does while a game runs --------------------------

    _GAMING_ROWS = (  # (setting, title, subtitle)
        (
            "pause_ai",
            N_("Pause AI during games"),
            N_("Unloads local AI models so they don't take GPU memory from your game"),
        ),
        (
            "use_cloud",
            N_("Use cloud provider during games"),
            N_(
                "Answers questions with your cloud model instead of pausing. "
                "Your prompts leave this computer."
            ),
        ),
        (
            "pause_indexing",
            N_("Pause file indexing during games"),
            N_("Stops scanning your files until the game ends"),
        ),
        (
            "steam_games",
            N_("Recognize Steam games automatically"),
            N_(
                "Starts game mode when a Steam game opens, even without a GameMode launch "
                "option. Turn off if you only want game mode for games that ask for it"
            ),
        ),
    )

    def _build_gaming_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title=_("Gaming"),
            description=_(
                "Game mode starts by itself when a game launched through Steam, Lutris, "
                "Heroic or a Windows program starts, and ends shortly after it closes."
            ),
        )
        settings = gaming_settings.load(self._gaming_path)
        self._gaming_switches: dict[str, Adw.SwitchRow] = {}
        for key, title, subtitle in self._GAMING_ROWS:
            row = Adw.SwitchRow(title=_(title), subtitle=_(subtitle))
            row.set_active(settings[key])
            row.connect("notify::active", self._on_gaming_changed, key)
            group.add(row)
            self._gaming_switches[key] = row
        self._gaming_switches["use_cloud"].set_sensitive(settings["pause_ai"])
        return group

    def _on_gaming_changed(self, row: Adw.SwitchRow, _pspec: object, key: str) -> None:
        value = row.get_active()
        if key == "pause_ai":
            self._gaming_switches["use_cloud"].set_sensitive(value)
        settings = gaming_settings.load(self._gaming_path)
        settings[key] = value
        try:
            gaming_settings.save(self._gaming_path, settings)
        except OSError:
            return  # read-only home: the switch still shows the choice
        # Tell a running game mode service now. Never start one just for this: it
        # reads the file when it starts.
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call(
                "org.axonos.Gaming",
                "/org/axonos/Gaming",
                "org.axonos.Gaming",
                "SetSetting",
                GLib.Variant("(sb)", (key, value)),
                None,
                Gio.DBusCallFlags.NO_AUTO_START,
                3000,
                None,
                None,
            )
        except GLib.Error:
            pass

    # -- Commands that run without asking ---------------------------------

    def _build_approvals_group(self) -> Adw.PreferencesGroup:
        self._approvals_group = Adw.PreferencesGroup(
            title=_("Commands that run without asking"),
            description=_(
                "Read-only commands you chose to “Always allow” on the "
                "confirmation card. Everything else always asks."
            ),
        )
        clear = Gtk.Button(label=_("Clear All"))
        clear.add_css_class("flat")
        clear.set_valign(Gtk.Align.CENTER)
        clear.connect("clicked", lambda _b: self._clear_approvals())
        self._approvals_group.set_header_suffix(clear)
        self._approval_rows: list[Gtk.Widget] = []
        self._refresh_approvals()
        return self._approvals_group

    def _refresh_approvals(self) -> None:
        for row in self._approval_rows:
            self._approvals_group.remove(row)
        self._approval_rows = []
        commands = command_approvals.load_approvals(self._approvals_path)
        if not commands:
            empty = Adw.ActionRow(title=_("None"))
            self._approvals_group.add(empty)
            self._approval_rows.append(empty)
            return
        for command in commands:
            row = Adw.ActionRow(title=command)
            row.set_use_markup(False)
            row.add_css_class("monospace")
            remove = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            remove.add_css_class("flat")
            remove.set_valign(Gtk.Align.CENTER)
            remove.set_tooltip_text(_("Ask again for this command"))
            remove.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [_("Stop allowing {command}").format(command=command)],
            )
            remove.connect("clicked", lambda _b, c=command: self._remove_approval(c))
            row.add_suffix(remove)
            self._approvals_group.add(row)
            self._approval_rows.append(row)

    def _remove_approval(self, command: str) -> None:
        command_approvals.remove_approval(command, self._approvals_path)
        self._refresh_approvals()

    def _clear_approvals(self) -> None:
        command_approvals.clear_approvals(self._approvals_path)
        self._refresh_approvals()

    # -- Spaces ------------------------------------------------------------

    def _build_spaces_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("Spaces"))
        if self._shell is None:
            group.set_description(
                _("These settings need the Axon Shell extension, which isn't installed here.")
            )
            return group

        route = Adw.SwitchRow(
            title=_("Move new windows to their Space"),
            subtitle=_("Axon picks a Space for each new window and asks when it isn't sure"),
        )
        self._shell.bind("auto-route-windows", route, "active", Gio.SettingsBindFlags.DEFAULT)
        group.add(route)

        osd = Adw.SwitchRow(
            title=_("AI summary when switching Spaces"),
            subtitle=_("Sends window titles to the selected model; off shows the window list"),
        )
        self._shell.bind("osd-ai-summary", osd, "active", Gio.SettingsBindFlags.DEFAULT)
        group.add(osd)

        self._spaces_row = Adw.ExpanderRow(
            title=_("Your Spaces"), subtitle=_("Rename, colour, reorder, add or remove them")
        )
        group.add(self._spaces_row)
        self._space_rows: list[Gtk.Widget] = []
        self._shell.connect("changed::spaces", lambda *_a: self._refresh_spaces())
        self._refresh_spaces()

        self._rules_row = Adw.ExpanderRow(title=_("Per-app rules"))
        group.add(self._rules_row)
        self._rule_rows: list[Gtk.Widget] = []
        self._shell.connect("changed::space-rules", lambda *_a: self._refresh_rules())
        self._refresh_rules()
        return group

    def _spaces(self) -> spaces.Spaces:
        assert self._shell is not None
        return spaces.clean_spaces(self._shell.get_value("spaces").unpack())

    def _save_spaces(self, wanted: spaces.Spaces) -> None:
        assert self._shell is not None
        self._shell.set_value("spaces", GLib.Variant("a(ss)", spaces.clean_spaces(wanted)))

    def _refresh_spaces(self) -> None:
        for row in self._space_rows:
            self._spaces_row.remove(row)
        current = self._spaces()
        self._space_rows = [
            self._build_space_row(i, name, color, len(current) > 1)
            for i, (name, color) in enumerate(current)
        ]
        add = Adw.ActionRow(title=_("Add a Space"), activatable=True)
        add.add_prefix(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add.set_sensitive(len(current) < spaces.MAX_SPACES)
        add.connect("activated", lambda _row: self._add_space())
        self._space_rows.append(add)
        for row in self._space_rows:
            self._spaces_row.add_row(row)

    def _build_space_row(self, index: int, name: str, color: str, removable: bool) -> Adw.EntryRow:
        row = Adw.EntryRow(
            title=_("Space {number}").format(number=index + 1), text=name, show_apply_button=True
        )
        row.connect("apply", lambda r: self._rename_space(index, r.get_text()))
        rgba = Gdk.RGBA()
        rgba.parse(color)
        colour = Gtk.ColorDialogButton(
            dialog=Gtk.ColorDialog(with_alpha=False), rgba=rgba, valign=Gtk.Align.CENTER
        )
        colour.set_tooltip_text(_("Colour of {space}").format(space=name))
        colour.connect("notify::rgba", lambda b, _p: self._recolor_space(index, b.get_rgba()))
        row.add_suffix(colour)
        earlier = Gtk.Button.new_from_icon_name("go-up-symbolic")
        earlier.add_css_class("flat")
        earlier.set_valign(Gtk.Align.CENTER)
        earlier.set_sensitive(index > 0)
        earlier.set_tooltip_text(_("Move up"))
        earlier.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Move {space} up").format(space=name)]
        )
        earlier.connect("clicked", lambda _b: self._move_space_up(index))
        row.add_suffix(earlier)
        remove = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        remove.add_css_class("flat")
        remove.set_valign(Gtk.Align.CENTER)
        remove.set_sensitive(removable)
        remove.set_tooltip_text(_("Remove. Its windows move to the Space before it"))
        remove.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Remove {space}").format(space=name)]
        )
        remove.connect("clicked", lambda _b: self._remove_space(index))
        row.add_suffix(remove)
        return row

    def _follow_rename(self, old: str, new: str | None) -> None:
        assert self._shell is not None
        rules = spaces.follow_rename(self._rules(), old, new)
        if rules != self._rules():
            self._shell.set_value("space-rules", GLib.Variant("a{ss}", rules))

    def _rename_space(self, index: int, name: str) -> None:
        current = self._spaces()
        old, color = current[index]
        wanted = spaces.clean_spaces([*current[:index], (name, color), *current[index + 1 :]])
        if len(wanted) != len(current):
            self._refresh_spaces()
            return
        self._save_spaces(wanted)
        self._follow_rename(old, wanted[index][0])

    def _recolor_space(self, index: int, rgba: Gdk.RGBA) -> None:
        current = self._spaces()
        parts = (round(c * 255) for c in (rgba.red, rgba.green, rgba.blue))
        current[index] = (current[index][0], "#{:02x}{:02x}{:02x}".format(*parts))
        self._save_spaces(current)

    def _move_space_up(self, index: int) -> None:
        current = self._spaces()
        current.insert(index - 1, current.pop(index))
        self._save_spaces(current)

    def _remove_space(self, index: int) -> None:
        current = self._spaces()
        if len(current) < 2:
            return
        name, _color = current.pop(index)
        self._save_spaces(current)
        self._follow_rename(name, None)

    def _add_space(self) -> None:
        assert self._shell is not None
        current = self._spaces()
        taken = {name.lower() for name, _color in current}
        names = (_("Space {number}").format(number=n) for n in range(len(current) + 1, 99))
        name = next(n for n in names if n.lower() not in taken)
        standard = self._shell.get_default_value("spaces").unpack()
        self._save_spaces([*current, (name, spaces.free_color(current, standard))])

    # -- Appearance --------------------------------------------------------

    def _build_appearance_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("Appearance"))
        if self._shell is None:
            group.set_description(
                _("These settings need the Axon Shell extension, which isn't installed here.")
            )
            return group
        group.add(self._build_keycaps_row())
        self._key_shape_row = self._build_choice_row(_("Key shape"), "key-shape", KEY_SHAPES)
        group.add(self._key_shape_row)
        self._taskbar_row = self._build_choice_row(_("Taskbar"), "taskbar-style", TASKBAR_STYLES)
        group.add(self._taskbar_row)
        return group

    def _build_choice_row(
        self, title: str, setting: str, choices: list[tuple[str, str]]
    ) -> Adw.ComboRow:
        """A drop-down for a string setting, applied at once."""
        assert self._shell is not None
        shell = self._shell
        values = [value for value, _name in choices]
        row = Adw.ComboRow(
            title=title, model=Gtk.StringList.new([_(name) for _value, name in choices])
        )
        row.set_selected(values.index(shell.get_string(setting)))
        row.connect(
            "notify::selected", lambda r, _p: shell.set_string(setting, values[r.get_selected()])
        )
        return row

    def _build_keycaps_row(self) -> Adw.ActionRow:
        """The keycap set picker, with the chosen set's name beside it."""
        assert self._shell is not None
        shell = self._shell
        row = Adw.ActionRow(title=_("Keycaps"))
        picker = KeycapPicker(shell)
        picker.set_margin_top(12)
        picker.set_margin_bottom(12)
        self._keycap_buttons = picker.buttons
        row.add_suffix(picker)

        def show_name(*_args: object) -> None:
            row.set_subtitle(keycaps_name(shell.get_string("keycaps")))

        show_name()
        handler = shell.connect("changed::keycaps", show_name)
        row.connect("destroy", lambda *_args: shell.disconnect(handler))
        return row

    def _rules(self) -> dict[str, str]:
        assert self._shell is not None
        return dict(self._shell.get_value("space-rules").unpack())

    def _refresh_rules(self) -> None:
        for row in self._rule_rows:
            self._rules_row.remove(row)
        self._rule_rows = []
        rules = self._rules()
        self._rules_row.set_subtitle(
            _("{count} saved").format(count=len(rules))
            if rules
            else _("None yet. Use “Always do this” on a notification.")
        )
        for key in sorted(rules):
            title, subtitle = describe_rule(key, rules[key])
            row = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=subtitle)
            remove = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            remove.add_css_class("flat")
            remove.set_valign(Gtk.Align.CENTER)
            remove.set_tooltip_text(_("Forget this rule"))
            remove.update_property(
                [Gtk.AccessibleProperty.LABEL], [_("Forget rule for {app}").format(app=title)]
            )
            remove.connect("clicked", lambda _b, k=key: self._remove_rule(k))
            row.add_suffix(remove)
            self._rules_row.add_row(row)
            self._rule_rows.append(row)

    def _remove_rule(self, key: str) -> None:
        assert self._shell is not None
        rules = self._rules()
        rules.pop(key, None)
        self._shell.set_value("space-rules", GLib.Variant("a{ss}", rules))
