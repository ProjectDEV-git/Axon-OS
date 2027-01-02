# Handoff

Copy the block below into a new agent session, opened in this repository. Everything after it is the record of
finished work that the prompt refers to.

## Prompt for the next agent

````text
You are continuing work on Axon OS, an AI-native Linux desktop (Ubuntu 24.04 and 26.04, GNOME Shell 45 to 50,
Python and GTK 4). Read AGENTS.md first, then the rest of HANDOFF.md, PRODUCT.md and docs/design-system.md.

GOAL
Make Axon excellent for productivity, gaming, research, everyday life and customisability, for students who
game, developers, and anyone else. It must look like a real operating system, not a website. The look is called
Keycaps: every app is a key, a theme is a set of keycaps. It is approved, so extend it and do not replace it.

WHERE THINGS ARE
- Main project: ProjectDEV-git/Axon-OS. Fork: kaorii-ako/Axon-OS-fork (git remote "fork").
- The account kaorii-ako is an admin of the main project. Work still goes through a pull request from the fork.
- Pull requests 33 to 38 are merged. Branch from origin/main. Ask the owner before publishing a release.

DO THESE IN ORDER. Finish one, test it, update HANDOFF.md, then stop and report.

1. Test what needs real hardware or real accounts. Every item is in a "Not tested" list in HANDOFF.md: games,
   the NVIDIA edition, a Google, Microsoft or Nextcloud account, idle time and video playback in the tracker.
   If you cannot run one, say so and do not tick it off.

RULES
- Use what exists: services/life_store.py, services/axon-context/life_api.py, apps/shared/, theme/tokens/.
- No inline code comments in new code.
- No hex colours, rgba( or @import in app CSS. Use the tokens. Text contrast is at least 4.5:1.
- Generated files come from scripts/gen_tokens.py, scripts/gen_icons.py and
  theme/wallpapers/generate_keycaps.py. Edit the source and run the script.
- After changing text in the interface, git add new files and run sh scripts/update-pot.sh.
- Check that a GSettings key exists before reading it. A missing key ends the app.
- Nothing the assistant proposes runs until the person clicks or presses Enter. Planner data never goes to a
  cloud model.
- Follow the ISO policy in AGENTS.md. Models and optional apps are downloads, never in the ISO.
- Never force push. Do not commit secrets or personal details.
- Report honestly: what you ran, what failed, and what you could not test.

CHECKS BEFORE EVERY PUSH
- ruff check apps/ services/ tests/ installer/
- the mypy and pytest commands in AGENTS.md; on Fedora use the command in HANDOFF.md under "Checks on this PC"
- python3 scripts/gen_tokens.py --check and sh scripts/update-pot.sh --check
- then wait for CI on the pull request and fix what it reports

Start by reading the files above, checking which pull requests are merged, and telling me in a few lines
what you will do first.
````

## Phases

- [x] 0: fix `main`
- [x] 1: finish Today, including the tracker
- [x] 2: Research
- [x] 3: make it theirs (welcome question, editable Spaces)
- [x] 4: finish gaming
- [x] 5: refresh outdated models
- [x] 6: bugs and gaps (order of Spaces, side taskbar, scanned PDFs, Downloads switch)
- [ ] ARTEX (not started, and not part of the prompt above)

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

- counting time while apps change focus, going idle, video playback, and the limit notification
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
- **Limits**: scanned PDFs are read with tesseract, in English only. Downloads is indexed only when turned on in Settings. Pages that need a login or
  JavaScript cannot be saved.
- Answers were checked with a real local model (`qwen3.5:9b`): two questions, both right, with the right PDF pages. Keyword
  search only, without the vector index.
- Opening at a page was checked against the source of Evince and Papers, which count from 1 like Axon. No real viewer was
  opened.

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
- The order of Spaces can be changed in Settings since Phase 6.
- The Space strip, the order, and moving windows when a Space is removed work in a headless GNOME Shell 50.6,
  and so do pins.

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
- Not tested: any game, the ProtonPlus command itself, and a real Darling.

## Phase 5

- The marketplace list was already renewed in Phase 0. Now also: the AI panel fallback model, context sizes for qwen3.5,
  qwen3.8, qwen3-coder, gemma4, gpt-oss and ministral-3, and stale names in comments, docs and the preview script.
- Every tag that `hardware_profiler` recommends exists at the Ollama registry with the size shown to the user.
- Cloud model names are read live from each provider, so none are hardcoded. Old local names stay in
  `context_window.py` because people may still have those models.

## Phase 6: bugs and gaps

- All bugs in the old work list are fixed, with tests: the Intent Bar start, "false" read as true, context search,
  folders named `build` above the indexed folder, validators that accepted a newline, the VirtualBox pointer, and
  `kernel/axon-winabi` (builds on kernel 7.2.11, not loaded).
- The claims from a4504cd, 9768c03 and 128c573 were checked against today's code. What was still true is fixed.
- New: order of Spaces, taskbar on the left side, text recognition for scanned PDFs, a Downloads switch (off by default).
- Recommended models checked on 2027-01-01. The Gemini default is now `gemini-helium`. `qwen4` exists only as a 37 GB
  model, so the local picks stay.
- The Shell never used Inter, because it rejects font lists with more than one quoted name. Fixed in `scripts/gen_tokens.py`.
- Start menu apps are now keys, like in the taskbar.
- Seen in a headless GNOME Shell 50.6: 12 keycap sets in light and dark, four key shapes, three taskbar styles, start
  menu, Spaces, Today starting, and turning the extension off and on.

## Phase 7: release testing (2027-01-01)

- Checked in headless GNOME Shell 45, 46, 47, 48 and 49: the side taskbar, clock, start menu, Spaces with windows, Today, and
  turning the extension off and on. Tooltips, the right-click menu and pins were checked on 50.6.
- A task typed into the Shell Intent Bar reaches the planner, and its "Due today" notification arrives.
- **Bugs fixed**: on GNOME 45 the whole desktop crashed when the extension was turned off; the Space strip touched a
  destroyed widget when the Shell closed; a 12-hour clock broke in the wrong place on the side taskbar.
- **Tests no longer write into the real home folder.** They created an empty `~/.local/share/axon` before.
- An ISO from `main` was installed in a virtual machine (UEFI, 1280x800): it boots, installs, signs in, and all Axon services run.
- **Bugs found there and fixed**: open Axon apps got a second, generic taskbar icon; Super opened GNOME's overview behind
  the start menu; a new window was sorted into a Space before its app was known, and the view did not follow it;
  Axon Terminal did not take typing at once and stayed open after `exit`; the boot check never ran; the installer's Back
  and Continue buttons were cut off on small screens.
- **Found in 2.0.0 and fixed** (pull request 38): the installer copies the running live system, so casper's live-only
  changes reached the installed disk. The screen never locked, `update-initramfs` did nothing, so a new kernel would have
  had no boot file, and an account named `axon` got admin rights without a password. `build/config/live-cleanup.sh` undoes
  this in the installer and on package upgrades. Upgrading an installed 2.0.0 with it was checked in the virtual machine.
- Updating 1.2.1 to 2.0.0 from the apt repository works. The updater window hid its own messages; fixed in the same request.
- The NVIDIA ISO installs, signs in and has the full 595 driver set. The driver has not run, there was no NVIDIA card.
- An ISO with the fix was installed from scratch: no live-only settings left, the boot file is rebuilt during installation,
  the lock screen asks for the password, and all eight services run. **2.0.1 was published on 2027-01-02** with this fix.
- Not tested: real hardware.

## Checks on this PC (Fedora, Python 3.14)

- UI tests run without touching the desktop:
  `dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1920x1080 -- python -m pytest tests/ -n 6 --dist loadscope`
  with `DISPLAY` and `WAYLAND_DISPLAY` unset and `GTK_IM_MODULE=gtk-im-context-simple`.
  Without `loadscope`, workers fight over the same D-Bus names. Without the input method setting, GTK's own Wayland
  input code sometimes crashes when a test closes a window with a focused text box (seen in `test_ui_today.py`).
- `test_intent_bar_fits_its_smallest_width[1.5]` fails by 1 px (481 of 480) because Inter is not installed. CI installs it.
- mypy needs `PyGObject-stubs==2.16.0`; 2.20 reports 4 errors that are also on `main`.
- bandit 1.8.3 crashes on Python 3.14, so the security scan only runs in CI.
- The Shell extension runs without touching the desktop. Use a separate `HOME` and `XDG_RUNTIME_DIR`, copy
  `shell/axon-shell` into `~/.local/share/gnome-shell/extensions/<uuid>`, compile its schemas, turn it on in a keyfile
  (`GSETTINGS_BACKEND=keyfile`), and inside `dbus-run-session` start
  `gnome-shell --headless --unsafe-mode --virtual-monitor 1440x900`. Drive it over D-Bus with `org.gnome.Shell.Eval`
  and `org.gnome.Shell.Screenshot`.
- `ruff format --check` lists 20 files that were already unformatted on `main`. CI does not check this.
