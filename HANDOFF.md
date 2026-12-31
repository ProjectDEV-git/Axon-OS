# Handoff

Branch `feat/life-research-gaming`, pushed to `kaorii-ako/Axon-OS-fork`. Never push to `main`, never force push.
One phase at a time: finish it, update this file, stop and report.

## Phases

- [x] 0: fix `main`
- [x] 1: finish Today, including the tracker
- [x] 2: Research
- [ ] 3: make it theirs (welcome question, editable Spaces)
- [ ] 4: finish gaming
- [ ] 5: refresh outdated models
- [ ] 6: ARTEX

## Decisions by the owner (2026-12-31)

- Tracker: base it on the features and layout of three organizeddashboard.com templates: Student Life OS,
  Habit Tracker Pro and ADHD Life Planner. The last one is called Steady in Axon, and is a page of Today. Rebuild in Keycaps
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

## Phase 1

- **Store** (`services/life_store.py`): courses, exams, goals by quarter, daily check-ins, minutes per app, app limits,
  monthly and yearly habits, `update_task`, and `parse_task` for typed lines. Existing files are upgraded when opened.
- **D-Bus** (`services/axon-context/life_api.py`): `AddTask`, `AddTaskLine` and `ListTasks` on `org.axonos.Context`, plus
  time per app. No new service, so no extra process in memory.
- **Brain**: tools `add_task` and `list_tasks`. Cloud models never get `list_tasks`. A task the user tells a cloud model to
  add has of course been seen by that model.
- **Intent Bar** (window and Shell versions): "add task essay by friday #Biology !high", "todo: buy milk", "my tasks",
  "what's due".
- **Today**: priority, project, editing, next exam, all-day events and events from GNOME accounts (read only). New pages:
  Steady, Study, Goals, Check-in, Time in apps. Habits also show the month and the year. New pages are built on first use.
- **Packages**: `gir1.2-ecal-2.0`, `gir1.2-edataserver-1.2`, `gir1.2-ical-3.0` (small bindings, rule B).
- **Template features left out**: thesis, finance, career and portfolio, journal beyond one line a day, weather and the
  growing tree. For ADHD Life Planner only the shop's summary could be read, so Steady is an own design.
- **Reminders**: one summary a day from 08:00 (tasks due, exams today and tomorrow) and a notice an hour before each
  exam. The switch is on the Study page (`remind_due` in `context.json`).

Not tested in a real GNOME session:

- typing a task into the Shell Intent Bar and seeing the reply
- counting time while apps change focus, going idle, video playback, and the limit and reminder notifications
- events from a real Google, Microsoft or Nextcloud account. Reading was tested against a private, empty Evolution Data
  Server with UTC, floating, time zone, weekly and all-day events.

## Phase 2

- **Documents**: PDF (`pdftotext` from `poppler-utils`), .docx, .odt and .pptx are indexed page by page. Sources name the
  page, and PDFs open there in Evince, Papers or Okular.
- **Web pages and notes**: Ask in Axon Files has "Save web page" and "New note". They are plain files in
  `Documents/Research`.
- **One kind at a time**: everything, documents, web pages, notes or code.
- **Stays here**: Ask used the selected model, so passages could go to a cloud model. It now always uses a model on this
  computer, and says so if there is none. `ask_files` is hidden from cloud models, and `search_files` gives file names only.
- **Bug fixed**: Ollama tags ending in `-cloud` run on ollama.com but were labelled "Local".
- **Limits**: scanned PDFs have no text to read (no OCR). Downloads is still not indexed. Pages that need a login or
  JavaScript cannot be saved.
- Not tested: opening a real viewer at a page, and answers from a real model.

## Phase 3

- **Spaces are yours**: the `spaces` key of Axon Shell holds name and colour, in Super+1 to Super+9 order. Axon Settings >
  Preferences > Spaces renames, colours, adds and removes them, and the desktop follows at once. Spaces changed by hand in
  `~/.axon/spaces.json` are taken over once. Windows of a removed Space move to the one before it.
- **Window routing** uses the user's own names (`ClassifyWindowFor`), and per-app rules follow a rename.
- **Welcome** asks "What will you use this computer for?" (`services/purposes.py`): Spaces, taskbar pins and optional apps
  (Zotero, Anki, LibreOffice, VSCodium, GIMP, Inkscape, Blender, Kdenlive), downloaded from Flathub, never in the ISO. The
  gaming step starts from "Nothing for now" unless games were picked.
- **Bugs fixed**: the welcome app erased every other setting in `context.json`, and the Python Intent Bar never read the
  Shell's Spaces.
- **Not done**: changing the order of Spaces.
- Not tested in a real GNOME session: the Shell side of all this (Space strip, moving windows when a Space is removed, pins).

## Phase 4

- **Playability list**: 131 Steam games instead of 9, from ProtonDB ratings, Steam's Linux flag and Are We Anti-Cheat Yet
  (2026-12-31). Overwatch was wrongly marked "Won't run" and Counter-Strike 2 was listed as needing Proton; both are fixed.
  Lookup matches whole words and nicknames (`cs2`, `gta v`).
- **"Will X run?"** in both Intent Bars, also "can I play X" and "does X run on linux".
- **Proton-GE** installs with ProtonPlus through its command line (572 MB, now counted in the size shown). It needs Steam
  to have been started once; until then the notification says to use Get Proton-GE in Game Center > Compatibility.
- **Docs**: `docs/mac-apps-experimental.md`, `docs/benchmarks/GATE.md`. There are no benchmark results, so no numbers.
- **Bugs fixed**: `axon-darling-run` could not start any `.app` (it is a folder) and skipped the Apple Silicon check for
  them; the catalog said the package contains the 450 MB Darling runtime, but it is only the launcher.
- Not tested: any game, the ProtonPlus command itself, a real Darling, and the Shell Intent Bar reply.

## Phase 5

- The marketplace list was already renewed in Phase 0. Now also: the AI panel fallback model, context sizes for qwen3.5,
  qwen3.8, qwen3-coder, gemma4, gpt-oss and ministral-3, and stale names in comments, docs and the preview script.
- Every tag that `hardware_profiler` recommends exists at the Ollama registry with the size shown to the user.
- Cloud model names are read live from each provider, so none are hardcoded. Old local names stay in
  `context_window.py` because people may still have those models.

## Checks on this PC (Fedora, Python 3.14)

- UI tests run without touching the desktop:
  `dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1920x1080 -- python -m pytest tests/ -n 6 --dist loadscope`
  with `DISPLAY` and `WAYLAND_DISPLAY` unset and `GTK_IM_MODULE=gtk-im-context-simple`.
  Without `loadscope`, workers fight over the same D-Bus names. Without the input method setting, GTK's own Wayland
  input code sometimes crashes when a test closes a window with a focused text box (seen in `test_ui_today.py`).
- `test_intent_bar_fits_its_smallest_width[1.5]` fails by 1 px (481 of 480) because Inter is not installed. CI installs it.
- mypy needs `PyGObject-stubs==2.16.0`; 2.20 reports 4 errors that are also on `main`.
- bandit 1.8.3 crashes on Python 3.14, so the security scan only runs in CI.
- CI runs on this branch through draft PR #33 (https://github.com/ProjectDEV-git/Axon-OS/pull/33).
- `ruff format --check` lists 20 files that were already unformatted on `main`. CI does not check this.
