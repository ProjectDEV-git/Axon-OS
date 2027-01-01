"""What a computer is for, and the Spaces, taskbar and apps that suit it."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from i18n import N_
from spaces import Spaces, clean_spaces, free_color

FILES = "org.gnome.Nautilus.desktop"
TODAY = "org.axonos.Today.desktop"
TERMINAL = "axon-terminal.desktop"
ASSISTANT = "axon-ai-panel.desktop"
GAME_CENTER = "org.axonos.GameCenter.desktop"
SETTINGS = "axon-settings.desktop"
WELCOME = "axon-welcome.desktop"


@dataclass(frozen=True)
class Purpose:
    """One answer to "What will you use this computer for?".

    ``apps`` are catalog ids with the desktop file to pin. The first is suggested.
    """

    id: str
    name: str
    summary: str
    spaces: tuple[str, ...]
    pins: tuple[str, ...] = ()
    apps: tuple[tuple[str, str], ...] = ()


OFFICE = ("libreoffice", "org.libreoffice.LibreOffice.desktop")
PURPOSES = (
    Purpose(
        "study",
        N_("Studying"),
        N_("Courses, notes and research"),
        ("Study", "Web", "Notes", "Files", "Chat"),
        (TODAY, ASSISTANT),
        (("zotero", "org.zotero.Zotero.desktop"), ("anki", "net.ankiweb.Anki.desktop"), OFFICE),
    ),
    Purpose(
        "code",
        N_("Coding"),
        N_("An editor, a terminal and docs side by side"),
        ("Code", "Terminal", "Web", "Files", "Notes"),
        (TERMINAL, ASSISTANT),
        (("vscodium", "com.vscodium.codium.desktop"),),
    ),
    Purpose(
        "games",
        N_("Playing games"),
        N_("The next steps set up launchers and drivers"),
        ("Games", "Chat", "Web", "Media"),
        ("steam.desktop", GAME_CENTER),
    ),
    Purpose(
        "work",
        N_("Work and office"),
        N_("Documents, mail and meetings"),
        ("Work", "Web", "Chat", "Files", "Notes"),
        (TODAY,),
        (OFFICE,),
    ),
    Purpose(
        "create",
        N_("Making things"),
        N_("Pictures, video and 3D"),
        ("Studio", "Files", "Web", "Media"),
        (),
        (
            ("gimp", "org.gimp.GIMP.desktop"),
            ("inkscape", "org.inkscape.Inkscape.desktop"),
            ("kdenlive", "org.kde.kdenlive.desktop"),
            ("blender", "org.blender.Blender.desktop"),
        ),
    ),
    Purpose(
        "everyday",
        N_("Everyday things"),
        N_("Browsing, video and staying in touch"),
        ("Web", "Media", "Chat", "Personal", "Files"),
        (TODAY,),
    ),
)


def pick(ids: Iterable[str]) -> list[Purpose]:
    """The purposes with these ids, in the order they are shown."""
    wanted = set(ids)
    return [purpose for purpose in PURPOSES if purpose.id in wanted]


def spaces_for(chosen: Sequence[Purpose], palette: Spaces) -> Spaces:
    """Spaces for *chosen*: the main one of each first, then the rest.

    Known names keep their colour from *palette*; new ones get a free one.
    """
    names = [purpose.spaces[0] for purpose in chosen]
    names += [name for purpose in chosen for name in purpose.spaces[1:]]
    colors = dict(palette)
    made: Spaces = []
    unique = [name for name, _color in clean_spaces((name, "") for name in names)]
    known = [(name, colors[name]) for name in unique if name in colors]
    for name in unique:
        made.append((name, colors.get(name) or free_color(known + made, palette)))
    return made


def taskbar_for(
    chosen: Sequence[Purpose], current: Sequence[str], apps: Iterable[str], browser: str = ""
) -> list[str]:
    """Pinned apps for *chosen*. *apps* are the catalog ids that will be installed.

    Pins the user added stay, and so does the installer in a live session.
    """
    apps = set(apps)
    offered = {pin for p in PURPOSES for pin in (*p.pins, *(d for _id, d in p.apps))}
    own = {FILES, SETTINGS, WELCOME, browser, *offered}
    pins = [browser, FILES]
    for purpose in chosen:
        pins += purpose.pins
        pins += [desktop for item, desktop in purpose.apps if item in apps]
    pins += [pin for pin in current if pin not in own]
    return list(dict.fromkeys(pin for pin in (*pins, SETTINGS) if pin))
