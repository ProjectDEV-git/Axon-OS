# Handoff

Branch `feat/life-research-gaming`, pushed to `kaorii-ako/Axon-OS-fork`. Never push to `main`, never force push.
One phase at a time: finish it, update this file, stop and report.

## Phases

- [x] 0: fix `main`
- [ ] 1: finish Today, including the tracker
- [ ] 2: Research
- [ ] 3: make it theirs (welcome question, editable Spaces)
- [ ] 4: finish gaming
- [ ] 5: refresh outdated models
- [ ] 6: ARTEX

## Decisions by the owner (2026-12-31)

- Tracker: base it on the features and layout of three organizeddashboard.com templates: Student Life OS,
  Habit Tracker Pro and ADHD Life Planner. The last one gets a different name in Axon. Rebuild in Keycaps
  inside Today. Do not copy their artwork, text or paid files.
- ARTEX means `BaaRai/ARTEX` (AGPL-3.0), an autonomous penetration testing tool. Optional download pinned by
  SHA-256, never in the ISO, stopped when unused. `artex onboard` sets up every provider. Axon Brain may start
  it and draft a task, but the person confirms the target and that they are authorized to test it before
  every run.
- No inline code comments in new code.

## Phase 0

- `pyproject.toml`: removed the stray `exclude` line that made the file invalid TOML.
- `brain_service.py`: removed the stale `_http_post`, `_game_mode_payload`, `_complete` and `_ollama_stream`.
  `_thinking_payload` now lives in `brain_http.py`.
- Failed downloads give the real reason again, in Brain and in the model marketplace. The marketplace also
  reported failed downloads as completed and refused to retry them; both are fixed.
- `AnthropicClient` no longer sends `temperature`. Current Claude models answer 400 to it, and the stale
  `_complete` was hiding that.
- `install-ollama-gpu.sh` restarts Ollama only as root. Without root it opened a password prompt, and the
  test for it hung.
- The terminal test uses an empty home folder, so a personal `.bashrc` cannot break it.

## Checks on this PC (Fedora, Python 3.14)

- UI tests run without touching the desktop:
  `dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1920x1080 -- python -m pytest tests/ -n 6 --dist loadscope`
  with `DISPLAY` and `WAYLAND_DISPLAY` unset and `GTK_IM_MODULE=gtk-im-context-simple`.
  Without `loadscope`, workers fight over the same D-Bus names. Without the input method setting, GTK's own Wayland
  input code sometimes crashes when a test closes a window with a focused text box (seen in `test_ui_today.py`).
- `test_intent_bar_fits_its_smallest_width[1.5]` fails by 1 px (481 of 480) because Inter is not installed. CI installs it.
- mypy needs `PyGObject-stubs==2.16.0`; 2.20 reports 4 errors that are also on `main`.
- bandit 1.8.3 crashes on Python 3.14, so the security scan only runs in CI.
- CI runs only for `main` and pull requests to `main`, so it has not run on this branch.
- `ruff format --check` lists 20 files that were already unformatted on `main`. CI does not check this.
