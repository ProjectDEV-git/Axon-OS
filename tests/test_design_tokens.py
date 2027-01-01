"""Checks on the single design-token source, theme/tokens/axon-tokens.json."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _gen_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_tokens", ROOT / "scripts" / "gen_tokens.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _gen_module()
TOKENS = GEN.load_tokens()  # full palettes, with the default keycaps filled in
VARIANTS = TOKENS["variants"]
KEYCAPS = GEN.keycap_names(TOKENS)


def _rgb(value: str, background: tuple[float, float, float] | None = None) -> tuple[float, ...]:
    """Parse #rrggbb or rgba(); blend alpha over *background* (0-255 floats)."""
    if value.startswith("#"):
        return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))
    m = re.match(r"rgba?\(([^)]*)\)", value)
    assert m, value
    parts = [float(p) for p in m.group(1).split(",")]
    r, g, b = parts[:3]
    a = parts[3] if len(parts) > 3 else 1.0
    if background is None or a == 1.0:
        return (r, g, b)
    br, bg_, bb = background
    return (r * a + br * (1 - a), g * a + bg_ * (1 - a), b * a + bb * (1 - a))


def _luminance(rgb: tuple[float, ...]) -> float:
    def channel(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(fg: str, bg: str) -> float:
    back = _rgb(bg)
    a, b = _luminance(_rgb(fg, back)), _luminance(back)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def test_variants_define_the_same_tokens() -> None:
    keys = {name: set(v) for name, v in VARIANTS.items()}
    assert set(keys) == {"dark", "light", "high-contrast"}
    assert keys["dark"] == keys["light"] == keys["high-contrast"]


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize("surface", ["bg", "surface", "surface_raised"])
def test_text_contrast_meets_wcag_aa(variant: str, surface: str) -> None:
    colours = VARIANTS[variant]
    minimum = 7.0 if variant == "high-contrast" else 4.5
    for text in ("fg", "fg_secondary", "fg_muted", "accent_text", "error", "success", "warning"):
        ratio = contrast(colours[text], colours[surface])
        assert ratio >= minimum, f"{variant}: {text} on {surface} is {ratio:.2f}:1"


@pytest.mark.parametrize("variant", sorted(VARIANTS))
def test_text_on_accent_and_focus_ring(variant: str) -> None:
    colours = VARIANTS[variant]
    assert contrast(colours["accent_fg"], colours["accent"]) >= 4.5
    # Non-text contrast (WCAG 1.4.11): focus ring vs the window background
    assert contrast(colours["focus_ring"], colours["bg"]) >= 3.0


def test_scales_are_px_or_ms() -> None:
    for group in ("space", "radius"):
        assert all(re.fullmatch(r"\d+px", v) for v in TOKENS[group].values()), group
    # pt, not px: px font sizes don't follow GNOME's Large Text setting
    assert all(re.fullmatch(r"\d+(\.\d+)?pt", v) for v in TOKENS["font_size"].values())
    assert all(re.fullmatch(r"\d+ms", v) for v in TOKENS["duration"].values())


def test_type_floor_and_tracking() -> None:
    # Nothing under 11px (8.25pt); large type tracks tighter, small type looser
    sizes = {k: float(v[:-2]) for k, v in TOKENS["font_size"].items()}
    assert min(sizes.values()) >= 8.25
    track = {k: float(v[:-2]) for k, v in TOKENS["letter_spacing"].items()}
    assert track["display"] < track["title"] < track["body"] <= track["small"]


def test_motion_tokens_follow_the_rules() -> None:
    durations = {k: int(v[:-2]) for k, v in TOKENS["duration"].items()}
    assert durations["instant"] <= 60  # surfaces opened from the keyboard
    assert max(durations.values()) <= 300  # UI motion stays under 300 ms
    for curve in TOKENS["easing"].values():
        assert curve.startswith("cubic-bezier(")
    assert "in" not in TOKENS["easing"], "no ease-in curve for UI"


def test_generated_files_are_up_to_date() -> None:
    stale = GEN.stale(GEN.generate())
    assert not stale, f"run python3 scripts/gen_tokens.py (stale: {[str(p) for p in stale]})"


def test_gtk_tokens_keep_legacy_names() -> None:
    css = GEN.gtk_css(TOKENS, "light")
    for legacy in ("bg_primary", "text_primary", "accent", "border", "accent_light"):
        assert f"@define-color {legacy} @axon_" in css
    assert f"@define-color axon_accent {VARIANTS['light']['accent']};" in css


def test_unknown_placeholder_fails_loudly() -> None:
    with pytest.raises(KeyError):
        GEN.render_shell("a { color: {{color.nope}}; }", TOKENS, "dark")
    assert "color: #000000;" in GEN.render_shell(
        "a { color: {{color.bg}}; }", TOKENS, "high-contrast"
    )
    assert "padding: 8px;" in GEN.render_shell("a { padding: {{space.md}}; }", TOKENS, "dark")


def test_shell_template_uses_tokens_for_colours() -> None:
    template = (ROOT / "shell" / "axon-shell" / "stylesheet.css.in").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", template), "use {{color.*}} tokens"
    assert "rgba(" not in template, "use {{color.*}} tokens"
    assert "Windows" not in template and "Acrylic" not in template


def test_every_shell_style_class_has_a_rule() -> None:
    js = " ".join(p.read_text() for p in (ROOT / "shell" / "axon-shell").glob("*.js"))
    used = set(re.findall(r"style_class: '([^']+)'", js))
    used |= set(re.findall(r"add_style_class_name\('([^']+)'\)", js))
    classes = {c for group in used for c in group.split() if c.startswith("axon-")}
    template = (ROOT / "shell" / "axon-shell" / "stylesheet.css.in").read_text()
    missing = sorted(c for c in classes if f".{c}" not in template)
    assert not missing, missing


def test_focusable_shell_widgets_have_a_focus_ring() -> None:
    template = (ROOT / "shell" / "axon-shell" / "stylesheet.css.in").read_text()
    for cls in (
        "axon-chip",
        "axon-intentbar-stop",
        "axon-dock-icon",
        "axon-startmenu-app-item",
        "axon-startmenu-file-item",
        "axon-startmenu-power-btn",
        "axon-dock-menu-item",
        "axon-space-chip",
        "axon-suggestion",
    ):
        rule = re.search(rf"\.{cls}:focus[^{{]*\{{\n(.*?)\n\}}", template, re.DOTALL)
        assert rule and "{{color.focus_ring}}" in rule.group(1), cls


def test_app_css_font_sizes_scale_with_large_text() -> None:
    for css in (ROOT / "apps").rglob("*.css"):
        text = css.read_text()
        assert not re.search(r"font-size:\s*[\d.]+px", text), f"{css}: use pt so Large Text works"
    template = (ROOT / "shell" / "axon-shell" / "stylesheet.css.in").read_text()
    assert not re.search(r"font-size:\s*[\d.]+px", template)


@pytest.mark.parametrize("keycaps", KEYCAPS)
@pytest.mark.parametrize("variant", ["dark", "light"])
def test_every_keycap_set_meets_contrast(keycaps: str, variant: str) -> None:
    colours = GEN.with_keycaps(TOKENS, keycaps)["variants"][variant]
    for surface in ("bg", "surface", "surface_raised"):
        for text in ("fg", "fg_secondary", "fg_muted", "accent_text"):
            ratio = contrast(colours[text], colours[surface])
            assert ratio >= 4.5, f"{keycaps}/{variant}: {text} on {surface} {ratio:.2f}"
    assert contrast(colours["accent_fg"], colours["accent"]) >= 4.5
    assert contrast(colours["focus_ring"], colours["bg"]) >= 3.0
    # The taskbar stays dark in light style, so it has its own text colours
    for text in ("bar_fg", "bar_muted"):
        assert contrast(colours[text], colours["bar"]) >= 4.5, f"{keycaps}/{variant}: {text}"
    for key in ("base", "mod", "accent", "extra"):
        ratio = contrast(colours[f"key_{key}_fg"], colours[f"key_{key}"])
        assert ratio >= 4.5, f"{keycaps}/{variant}: {key} key {ratio:.2f}"


def _schema_choices(key: str) -> list[str]:
    schemas = ROOT / "shell" / "axon-shell" / "schemas"
    tree = ET.parse(schemas / "org.gnome.shell.extensions.axon-shell.gschema.xml")
    return [c.attrib["value"] for c in tree.iterfind(f".//key[@name='{key}']/choices/choice")]


def test_keycap_choices_match_the_schema_and_shell() -> None:
    assert _schema_choices("keycaps") == KEYCAPS
    js = (ROOT / "shell" / "axon-shell" / "ui-logic.js").read_text()
    listed = re.search(r"export const KEYCAPS = Object.freeze\(\[([^\]]+)\]\)", js)
    assert listed and re.findall(r"'([a-z]+)'", listed.group(1)) == KEYCAPS


def test_classes_the_dock_builds_by_name_have_rules() -> None:
    template = (ROOT / "shell" / "axon-shell" / "stylesheet.css.in").read_text()
    shapes = [s for s in _schema_choices("key-shape") if s != "sculpted"]  # the plain .axon-key
    names = [f"axon-keys-{s}" for s in shapes] + [f"axon-key-{g}" for g in ("base", "mod", "extra")]
    for name in (
        *names,
        "axon-key-pressed",
        "axon-dock-dot-active",
        "axon-taskbar-floating",
        "axon-taskbar-side",
    ):
        assert f".{name}" in template, name


def test_shell_keycaps_change_colours_only() -> None:
    folder = ROOT / "shell" / "axon-shell" / "keycaps"
    css = (folder / "harbour-dark.css").read_text()
    colours = GEN.with_keycaps(TOKENS, "harbour")["variants"]["dark"]
    assert ".axon-suggestion-selected" in css and colours["focus_ring"] in css
    assert "{{" not in css
    assert not re.search(r"^\s*(padding|margin|width|height|font-size)", css, re.MULTILINE)
    # One pair per set, plus the shared high-contrast sheet: nothing left over
    expected = {f"{n}-{v}.css" for n in KEYCAPS for v in ("dark", "light")} | {"high-contrast.css"}
    assert {f.name for f in folder.glob("*.css")} == expected


def test_every_keycap_set_has_its_wallpapers() -> None:
    folder = ROOT / "theme" / "wallpapers"
    expected = {f"axon-keycaps-{n}-{v}.png" for n in KEYCAPS for v in ("light", "dark")}
    assert {f.name for f in folder.glob("axon-keycaps-*.png")} == expected
    listing = ET.parse(folder / "axon-backgrounds.xml")
    files = [e.text or "" for tag in ("filename", "filename-dark") for e in listing.iter(tag)]
    listed = {name.rpartition("/")[2] for name in files}
    assert expected <= listed
    assert all((folder / name).is_file() for name in listed)
    # The ISO's default wallpaper must be one that ships
    setup = (ROOT / "build" / "config" / "chroot-setup.sh").read_text()
    defaults = re.findall(r"backgrounds/axon/([\w-]+\.png)", setup)
    assert defaults and set(defaults) <= expected


@pytest.mark.parametrize("keycaps", KEYCAPS)
def test_terminal_colours_are_readable_on_every_set(keycaps: str) -> None:
    source = (ROOT / "apps/axon-terminal/terminal_widget.py").read_text(encoding="utf-8")
    block = source.split("_PALETTE_HEX = [")[1].split("]")[0]
    palette = re.findall(r"#[0-9A-Fa-f]{6}", block)
    assert len(palette) == 16
    css = (ROOT / f"apps/shared/keycaps/{keycaps}-dark.css").read_text(encoding="utf-8")
    colours = dict(re.findall(r"@define-color (\w+) ([^;]+);", css))
    background = colours["axon_bg"]
    assert contrast(colours["axon_fg"], background) >= 4.5
    assert contrast(colours["axon_accent_text"], background) >= 3  # the cursor
    # Slot 0 is black by definition and slot 8 is the dim grey
    for slot in (*range(1, 8), *range(9, 16)):
        assert contrast(palette[slot], background) >= 4.5, f"{keycaps}: slot {slot}"
    assert contrast(palette[8], background) >= 3


def test_shell_font_lists_have_no_quotes():
    """GNOME Shell ignores a font list with a second quoted name."""
    for css in (ROOT / "shell/axon-shell").glob("stylesheet*.css"):
        families = [line for line in css.read_text().splitlines() if "font-family" in line]
        assert families and not any('"' in line for line in families), css.name
