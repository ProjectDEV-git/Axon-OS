#!/usr/bin/env python3
"""Generate Axon's GTK and GNOME Shell styles from the design tokens.

Source: theme/tokens/axon-tokens.json (see that file for the token names).

Outputs:
  apps/shared/axon-design-tokens.css        GTK @define-color, dark (default)
  apps/shared/axon-design-tokens-light.css  GTK @define-color, light
  apps/shared/axon-design-tokens-hc.css     GTK @define-color, high contrast
  shell/axon-shell/stylesheet.css           Shell, dark (fallback)
  shell/axon-shell/stylesheet-dark.css      Shell, dark (GNOME 46+ picks it)
  shell/axon-shell/stylesheet-light.css     Shell, light
  theme/axon-gtk/gtk-dark.css               system GTK 4 theme: GTK's own default
                                            theme plus the Axon accent, focus ring
                                            and selection
  theme/axon-gtk/libadwaita.css             the same accent for libadwaita apps
                                            (installed as ~/.config/gtk-4.0/gtk.css)
  apps/shared/keycaps/*.css                 GTK colours for each keycap set, dark and
                                            light (Axon Preferences > Appearance)
  shell/axon-shell/keycaps/*.css            Shell colours for each keycap set, plus one
                                            high-contrast file

GNOME Shell's St CSS has no variables or @define-color, so the Shell
stylesheet is rendered from shell/axon-shell/stylesheet.css.in, replacing
placeholders such as {{color.accent}}, {{space.md}}, {{radius.lg}},
{{font.family}}, {{font_size.md}}, {{font_weight.bold}}, {{duration.fast}},
{{focus.width}} and {{shadow}}.

Usage:
  python3 scripts/gen_tokens.py          write the files
  python3 scripts/gen_tokens.py --check  exit 1 if any file is out of date
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKENS_FILE = ROOT / "theme" / "tokens" / "axon-tokens.json"
SHELL_TEMPLATE = ROOT / "shell" / "axon-shell" / "stylesheet.css.in"
GTK_OUT = {
    "dark": ROOT / "apps" / "shared" / "axon-design-tokens.css",
    "light": ROOT / "apps" / "shared" / "axon-design-tokens-light.css",
    "high-contrast": ROOT / "apps" / "shared" / "axon-design-tokens-hc.css",
}
GTK_KEYCAPS_DIR = ROOT / "apps" / "shared" / "keycaps"
SHELL_KEYCAPS_DIR = ROOT / "shell" / "axon-shell" / "keycaps"
DEFAULT_KEYCAPS = "classic"
INK, PAPER = "#17181C", "#FFFFFF"
GTK_THEME_OUT = ROOT / "theme" / "axon-gtk" / "gtk-dark.css"
LIBADWAITA_OUT = ROOT / "theme" / "axon-gtk" / "libadwaita.css"
SHELL_OUT = {
    ROOT / "shell" / "axon-shell" / "stylesheet.css": "dark",
    ROOT / "shell" / "axon-shell" / "stylesheet-dark.css": "dark",
    ROOT / "shell" / "axon-shell" / "stylesheet-light.css": "light",
}

# Names the existing app CSS already uses, kept as aliases of the new tokens.
LEGACY_ALIASES = {
    "bg_primary": "bg",
    "bg_secondary": "surface",
    "bg_surface": "surface_raised",
    "text_primary": "fg",
    "text_secondary": "fg_secondary",
    "text_muted": "fg_muted",
    "accent": "accent",
    "accent_hover": "accent_hover",
    "accent_active": "accent_hover",
    "accent_light": "accent_text",
    "border": "border",
    "success": "success",
    "error": "error",
    "cyan": "info",
}

_NOT_COLOURS = {"shadow"}
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)(?:\.([a-z_-]+))?\s*\}\}")


def header(kind: str) -> str:
    return (
        f"/* {kind} generated from theme/tokens/axon-tokens.json by scripts/gen_tokens.py.\n"
        " * Do not edit: change the tokens or the template and run the script. */\n"
    )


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
    """Return *a* moved towards *b* by *amount* (0 to 1)."""
    pairs = ((int(a[i : i + 2], 16), int(b[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * amount):02X}" for x, y in pairs)


def on(colour: str) -> str:
    """Return the ink that reads best on a colour."""
    return max((INK, PAPER), key=lambda ink: contrast(ink, colour))


def fade(colour: str, alpha: float) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def readable(colour: str, ink: str, grounds: list[str], ratio: float = 4.5) -> str:
    """Move *colour* towards *ink* just far enough to read on every ground."""
    steps = (mix(colour, ink, i / 20) for i in range(21))
    return next((c for c in steps if min(contrast(c, g) for g in grounds) >= ratio), ink)


def keycap_colours(caps: dict, status: dict, dark: bool) -> dict[str, str]:
    """Every colour of one variant, worked out from a keycap set's five colours."""
    base, mod, accent, extra = caps["base"], caps["mod"], caps["accent"], caps["extra"]
    if dark:
        win = mix(mod, "#16171B", 0.62)
        side, head, fg = mix(win, "#000000", 0.22), mix(win, PAPER, 0.09), "#F1EFEA"
    else:
        side = base if light(base) > 0.4 else mix(base, PAPER, 0.88)
        win, head, fg = mix(side, PAPER, 0.5), mix(side, mod, 0.12), INK
    # The keyboard case: darker than the modifier keys, unless those are already near black
    bar = mix(mod, "#0E0F12", 0.5) if light(mod) > 0.03 else mix(mod, PAPER, 0.17)
    bar_fg = "#F1EFEA"
    grounds = [win, side, head]
    out = {
        "bg": win,
        "surface": side,
        "surface_raised": head,
        "popup": win,
        "material": win,
        "material_edge": mix(win, PAPER, 0.12 if dark else 0.6),
        "fg": fg,
        "fg_secondary": readable(mix(fg, win, 0.24), fg, grounds),
        "fg_muted": readable(mix(fg, win, 0.36), fg, grounds),
        "border": mix(win, fg, 0.18),
        "border_strong": readable(mix(win, fg, 0.5), fg, [win, side], 3),
        "hover": fade(fg, 0.07),
        "active": fade(fg, 0.13),
        "accent": accent,
        "accent_hover": mix(accent, "#000000" if on(accent) == PAPER else PAPER, 0.12),
        "accent_fg": on(accent),
        "accent_text": readable(accent, fg, grounds),
        "accent_subtle": fade(accent, 0.24 if dark else 0.18),
        "info": readable(extra, fg, grounds),
        "focus_ring": readable(accent, fg, grounds, 3),
        "bar": bar,
        "bar_fg": bar_fg,
        "bar_muted": readable(mix(bar_fg, bar, 0.3), bar_fg, [bar]),
        "bar_hover": fade(bar_fg, 0.10),
        "bar_active": fade(bar_fg, 0.18),
        "bar_accent": readable(accent, bar_fg, [bar]),
        "bar_edge": mix(bar, PAPER, 0.1),
        "shadow": status["shadow"],
    }
    for name in ("success", "warning", "error"):
        out[name] = readable(status[name], fg, grounds)
    # Each key: top face, printed symbol, and the darker front edge
    for name in ("base", "mod", "accent", "extra"):
        face = caps[name]
        # A modifier key close to the case colour would vanish into the taskbar
        if name == "mod" and contrast(face, bar) < 1.25:
            face = mix(face, PAPER, 0.17)
        out |= {
            f"key_{name}": face,
            f"key_{name}_fg": on(face),
            f"key_{name}_edge": mix(face, "#000000", 0.24),
        }
    return out


def with_keycaps(tokens: dict, name: str) -> dict:
    """*tokens* with the dark and light variants coloured by one keycap set."""
    variants = {**tokens["variants"]}
    for variant in ("dark", "light"):
        variants[variant] = keycap_colours(
            tokens["keycaps"][name], variants[variant], variant == "dark"
        )
    return {**tokens, "variants": variants}


def load_tokens(path: Path = TOKENS_FILE) -> dict:
    """The tokens with full dark and light palettes from the default keycap set."""
    return with_keycaps(json.loads(path.read_text(encoding="utf-8")), DEFAULT_KEYCAPS)


def gtk_css(tokens: dict, variant: str) -> str:
    """@define-color lines for one variant: axon_* names plus legacy aliases."""
    colours = tokens["variants"][variant]
    lines = [header("GTK colour tokens"), f"/* Variant: {variant} */", ""]
    for name, value in colours.items():
        if name not in _NOT_COLOURS:
            lines.append(f"@define-color axon_{name} {value};")
    lines += ["", "/* Names used by older app stylesheets */"]
    for alias, target in LEGACY_ALIASES.items():
        lines.append(f"@define-color {alias} @axon_{target};")
    return "\n".join(lines) + "\n"


def render_shell(template: str, tokens: dict, variant: str) -> str:
    """Fill the Shell template's {{group.name}} placeholders for *variant*."""
    colours = tokens["variants"][variant]

    def value(match: re.Match[str]) -> str:
        group, name = match.group(1), match.group(2)
        if group == "shadow" and name is None:
            return str(colours["shadow"])
        if group == "color" and name in colours:
            return str(colours[name])
        if group == "font":
            # St drops a whole font list that has a second quoted name
            return str(tokens["font"][name]).replace('"', "")
        if name is not None and group in tokens and name in tokens[group]:
            return str(tokens[group][name])
        raise KeyError(f"unknown token {match.group(0)}")

    return (
        header("Shell stylesheet")
        + f"/* Variant: {variant} */\n\n"
        + _PLACEHOLDER.sub(value, template)
    )


def keycap_names(tokens: dict) -> list[str]:
    return [name for name in tokens["keycaps"] if not name.startswith("$")]


def gtk_keycaps_css(tokens: dict, name: str, variant: str) -> str:
    """One keycap set's colours for Axon apps; loaded after the token file."""
    lines = [
        gtk_css(with_keycaps(tokens, name), variant).replace(
            f"/* Variant: {variant} */", f"/* Keycaps: {name}, variant: {variant} */", 1
        ),
        # libadwaita's own widgets (windows, switches, suggested buttons, links)
        "/* libadwaita names */",
        "@define-color accent_bg_color @axon_accent;",
        "@define-color accent_fg_color @axon_accent_fg;",
        "@define-color accent_color @axon_accent_text;",
        "@define-color window_bg_color @axon_bg;",
        "@define-color window_fg_color @axon_fg;",
        "@define-color view_bg_color @axon_bg;",
        "@define-color view_fg_color @axon_fg;",
        "@define-color headerbar_bg_color @axon_surface_raised;",
        "@define-color headerbar_fg_color @axon_fg;",
        "@define-color sidebar_bg_color @axon_surface;",
        "@define-color sidebar_fg_color @axon_fg;",
        "@define-color card_bg_color @axon_surface;",
        "@define-color card_fg_color @axon_fg;",
        "@define-color popover_bg_color @axon_popup;",
        "@define-color popover_fg_color @axon_fg;",
        "@define-color dialog_bg_color @axon_bg;",
        "@define-color dialog_fg_color @axon_fg;",
    ]
    return "\n".join(lines) + "\n"


_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_COLOUR_TOKEN = re.compile(r"\{\{\s*(color\.\w+|shadow)\s*\}\}")


def colour_rules(template: str) -> str:
    """The template's rules cut down to the declarations that use a colour."""
    # Placeholders contain braces; swap them out while finding the rules
    hidden = re.sub(r"\{\{\s*([a-z_]+(?:\.[a-z_-]+)?)\s*\}\}", r"@@\1@@", template)
    out = []
    for selector, body in _RULE.findall(_COMMENT.sub("", hidden)):
        body = re.sub(r"@@([^@]+)@@", r"{{\1}}", body)
        decls = [line.strip() for line in body.split(";") if _COLOUR_TOKEN.search(line)]
        # St keeps the extension's main stylesheet ahead of later ones on equal
        # specificity, so the override marks its declarations important to win.
        decls = [d if d.endswith("!important") else f"{d} !important" for d in decls]
        if decls:
            out.append(selector.strip() + " {\n" + "".join(f"    {d};\n" for d in decls) + "}\n")
    return "\n".join(out)


def shell_keycaps_css(tokens: dict, template: str, name: str, variant: str) -> str:
    return render_shell(colour_rules(template), with_keycaps(tokens, name), variant).replace(
        f"/* Variant: {variant} */", f"/* Keycaps: {name}, variant: {variant} */", 1
    )


def gtk_theme_css(tokens: dict) -> str:
    """The system GTK 4 theme: GTK's built-in default theme with Axon colours.

    GTK's default theme already has neutral greys; only the accent, the focus
    ring and selections change, so non-libadwaita apps look native.
    """
    c = tokens["variants"]["dark"]
    return (
        header("GTK 4 theme")
        + '@import url("resource:///org/gtk/libgtk/theme/Default/Default-dark.css");\n\n'
        + "/* Focus ring */\n"
        + f"*:focus-visible {{\n  outline-color: {c['focus_ring']};\n}}\n\n"
        + "/* Selected text and rows */\n"
        + f"selection, row:selected {{\n  background-color: {c['accent_subtle']};\n}}\n\n"
        + "/* The one main action and checked controls */\n"
        + "button.suggested-action, button.default {\n"
        + f"  background-color: {c['accent']};\n  color: {c['accent_fg']};\n}}\n\n"
        + f"button.suggested-action:hover {{\n  background-color: {c['accent_hover']};\n}}\n\n"
        + "check:checked, radio:checked, switch:checked {\n"
        + f"  background-color: {c['accent']};\n  color: {c['accent_fg']};\n}}\n\n"
        + f"link, button.link {{\n  color: {c['accent_text']};\n}}\n"
    )


def libadwaita_css(tokens: dict) -> str:
    """libadwaita apps ignore the GTK theme but read the user's gtk.css."""
    light = tokens["variants"]["light"]
    return (
        header("libadwaita accent")
        + "/* Fills that hold white text in both light and dark style; text colours\n"
        + " * stay libadwaita's own, which already differ per style. */\n"
        + f"@define-color accent_bg_color {light['accent']};\n"
        + f"@define-color accent_fg_color {light['accent_fg']};\n"
        + f"@define-color destructive_bg_color {light['error']};\n"
    )


def generate(tokens: dict | None = None, template: str | None = None) -> dict[Path, str]:
    """Every output file and its expected content."""
    tokens = tokens if tokens is not None else load_tokens()
    template = template if template is not None else SHELL_TEMPLATE.read_text(encoding="utf-8")
    out = {path: gtk_css(tokens, variant) for variant, path in GTK_OUT.items()}
    for path, variant in SHELL_OUT.items():
        out[path] = render_shell(template, tokens, variant)
    for name in keycap_names(tokens):
        for variant in ("dark", "light"):
            file = f"{name}-{variant}.css"
            out[GTK_KEYCAPS_DIR / file] = gtk_keycaps_css(tokens, name, variant)
            out[SHELL_KEYCAPS_DIR / file] = shell_keycaps_css(tokens, template, name, variant)
    # High contrast looks the same whichever set is chosen
    out[SHELL_KEYCAPS_DIR / "high-contrast.css"] = render_shell(
        colour_rules(template), tokens, "high-contrast"
    )
    out[GTK_THEME_OUT] = gtk_theme_css(tokens)
    out[LIBADWAITA_OUT] = libadwaita_css(tokens)
    return out


def stale(files: dict[Path, str]) -> list[Path]:
    """Outputs whose content on disk differs from *files*."""
    return [
        p for p, text in files.items() if not p.is_file() or p.read_text(encoding="utf-8") != text
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if outputs are out of date")
    args = parser.parse_args(argv)
    files = generate()
    out_of_date = stale(files)
    if args.check:
        for path in out_of_date:
            sys.stdout.write(f"out of date: {path.relative_to(ROOT)}\n")
        if out_of_date:
            sys.stdout.write("Run: python3 scripts/gen_tokens.py\n")
        return 1 if out_of_date else 0
    for path in out_of_date:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(files[path], encoding="utf-8")
        sys.stdout.write(f"wrote {path.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
