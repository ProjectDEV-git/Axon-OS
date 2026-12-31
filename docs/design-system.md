# Axon design system

How Axon looks and moves, where each value lives, and how to change it.
The rules come from three published design skills, read in full when this
was built: Emil Kowalski's `emil-design-eng` and `apple-design`
(github.com/emilkowalski/skills) and Leon Lin's `taste-skill`, app-screen
rules (github.com/Leonxlnx/taste-skill). Where they disagree, the choice is
written down below.

## One source, generated everywhere

| What | Source | Generator | Outputs |
|---|---|---|---|
| Colours, keycap sets, type, radii, motion | `theme/tokens/axon-tokens.json` | `scripts/gen_tokens.py` | GTK tokens in `apps/shared/`, Shell stylesheets in `shell/axon-shell/`, one stylesheet per keycap set and style in the `keycaps/` folder of each, the system GTK theme and the libadwaita accent in `theme/axon-gtk/` |
| App icons | `scripts/gen_icons.py` | same | `theme/axon-icons/scalable/apps`, `theme/axon-icons/symbolic/apps` |
| The mark (raster) | `theme/axon_mark.py` | Plymouth, GRUB and installer generators | `plymouth/axon-splash/`, `theme/grub/axon/`, `installer/branding/axon/` |
| Wallpapers | `theme/wallpapers/generate_keycaps.py` | same | `axon-keycaps-<set>-light.png` and `-dark.png`, `axon-backgrounds.xml` |

Run `python3 scripts/gen_tokens.py` and `python3 scripts/gen_icons.py` after
any change; the tests fail while an output is stale. The wallpaper generator needs
Pillow, so tests only check that every set has its files.

## Colour

Every app is a key, and a theme is a keycap set that recolours the whole desktop:
taskbar, windows, Axon apps and wallpaper.

- A set is five colours in the `keycaps` group: `base` (the light keys, and the
  windows in light style), `mod` (the dark keys, and the taskbar), `accent`,
  `extra` and `desk` (the wallpaper). The generator derives every other colour.
- There are 12 sets. Classic is the default; the rest are in Axon Preferences >
  Appearance, next to the key shape and the taskbar style.
- The accent marks focus, selection and the one main action, nothing else.
- Every text colour passes WCAG AA (4.5:1) on every surface and on every key, in
  every set, light and dark. High contrast has one stylesheet of its own at
  7:1, whichever set is chosen. Tests check all of them.
- Status uses colour plus an icon or a word, never colour alone.
- Space colours are identity, not text: the OSD shows them as a swatch.

To add a set: add its five colours to the tokens, its name to `KEYCAPS` in
`shell/axon-shell/ui-logic.js` and `apps/axon-settings/preferences_window.py`, and
to the `keycaps` choices in the GSettings schema, then run the token and
wallpaper generators. Tests fail if any of these is missed.

## Type

Inter, in pt so Large Text works. Floor 11 px, app titles at most 32 px.
Tracking is size-specific: tighter on large text (-0.6 px at display size),
0 on body, slightly looser on small labels. No tracked uppercase labels.

Capitalisation follows the platform (GNOME HIG and Apple HIG agree): Title
Case for window titles, buttons, menu items and headings ("Get Started",
"Pinned Apps"); sentence case for descriptions, row labels, tooltips and
status text ("Move new windows to their Space").

## Surfaces

- Everything is opaque and flat: a tone step or a 1px line between surfaces,
  shadows only on what floats (menus, popovers, tooltips, the floating taskbar).
- A key has a flat top and a darker front edge below it. The focused app's key is
  pressed down: the edge shrinks and the top moves by the same amount.
- The taskbar stays dark in light style. It spans the bottom of the screen, or
  floats inside the screen edges (`taskbar-style`).
- Radii: 6 controls, 8 cards, 14 floating panels, 20 the largest surfaces. Key
  corners follow the key shape instead (sculpted, low, round or block).

## Motion

From `MOTION` in `shell/axon-shell/ui-logic.js` and `duration`/`easing` in the
tokens:

- Surfaces opened from the keyboard many times a day (Intent Bar, Space
  switcher, Space OSD, the Start Menu from Super) fade in 50 ms. Emil's rule
  is no animation at all; the owner asked for a 50 ms fade so they don't
  appear harshly.
- Mouse-opened menus grow from 0.97 out of the button that opened them in
  160 ms and leave the same way in 110 ms. Nothing appears from scale 0.
- Strong ease-out curves; never ease-in; no bounce (bounce is only for a
  flick, and Axon has none). Tests ban ease-in and bounce in the Shell.
- Pressed controls scale to 0.95 to 0.97 on press, not on release.
- Interruptible: reopening the Start Menu while it closes reverses it.
- Every animation honours Reduced Motion (`enable-animations`).

## Icons

Original artwork (no redrawn Apple icons): one 128-unit grid, one flat two-tone
keycap in the Classic colours, one filled one-colour symbol each, plus the symbol
alone at 16 px, which GTK recolours. No gradients, glow or outlines. The taskbar
prints the symbol on a key in the chosen set's colours. Emoji are never used as
icons; a test checks the UI strings.

## Copy

- Say what a thing is. "Recent files", not "Recommended files".
- Never promise AI is local-only: cloud models are supported. Only the
  origin indicator says "Local", and only after checking the selected model.
  A test rejects phrases like "Zero Cloud" or "Entirely local".

## Where the skills disagree

| Question | Apple | Taste | Axon |
|---|---|---|---|
| Glass | Translucent chrome shows hierarchy | No glass on app screens | None: taskbar, menus and apps are opaque |
| Accent hue | Any | No violet or indigo | The user's keycap set decides; Classic is brick red |
| Keyboard surfaces | Respond instantly | — | 50 ms fade (owner's choice over Emil's "none") |
| Gradients | Fine in icons | Banned on UI | None, including app icons |
| Capitalisation | Title case for buttons and titles | Sentence case labels | Platform rule: Title Case for buttons, titles and headings; sentence case for labels and descriptions |
