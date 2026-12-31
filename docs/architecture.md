# Axon OS Architecture

## Overview

Axon OS is an AI-native desktop operating system built on Ubuntu 26.04 LTS (24.04 is still supported) with GNOME Shell. The system is designed around two centralized D-Bus services — **Axon Brain** and **Axon Context** — that provide a shared AI backbone for all desktop components. Models run locally through Ollama by default; cloud models can be connected as well, and what is sent to them leaves the computer. Tasks, courses, check-ins and time in apps stay in a local file, and cloud models cannot read the task list.

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────┐
│                          User                               │
└─────────────────────────┬───────────────────────────────────┘
                          │
            ┌─────────────▼────────────────────────┐
            │           GNOME Shell                │
            │                                      │
            │  ┌──────────┐  ┌──────────────────┐  │
            │  │Intent Bar│  │   AI Panel        │  │
            │  └────┬─────┘  └───┬──────────────┘  │
            │       │            │                 │
            │  ┌────▼────────────▼────┐  ┌──────┐  │
            │  │   Space Manager     │  │ Dock │  │
            │  │  (AI auto-routing)  │  │      │  │
            │  └──────────┬──────────┘  └──┬───┘  │
            └─────────────┼────────────────┼──────┘
                          │  D-Bus         │
         ┌────────────────┼────────────────┼──────────────┐
         │                │                │              │
┌────────▼─────────┐ ┌───▼──────────┐ ┌───▼───────────┐  │
│ org.axonos.Brain │ │ org.axonos.  │ │ AI-Native     │  │
│                  │ │   Context    │ │ Applications  │  │
│ ├ Generate()     │ │              │ │               │  │
│ ├ SendMessage()  │ │ ├ Window     │ │ ├ Terminal    │  │
│ ├ ClassifyIntent │ │ │  tracking  │ │ ├ Files       │  │
│ ├ ClassifyWindow │ │ ├ Clipboard  │ │ └ Settings    │  │
│ ├ PullModel()    │ │ │  hooks     │ └───────────────┘  │
│ ├ ListModels()   │ │ ├ Open file  │                    │
│ ├ GetStatus()    │ │ │  scanning  │                    │
│ └ Conversations  │ │ └ Terminal   │                    │
│   (SQLite CRUD)  │ │   history   │                    │
└────────┬─────────┘ └─────────────┘                    │
         │ HTTP (localhost:11434)                        │
┌────────▼─────────┐                                    │
│  Ollama Daemon   │◄───────────────────────────────────┘
│  (systemd user)  │
└────────┬─────────┘
         │ llama.cpp / CUDA / ROCm
┌────────▼─────────┐
│   GPU / CPU      │
└──────────────────┘
```

## Core Services

### Axon Brain (`org.axonos.Brain`)

The Brain is the central AI gateway for the entire operating system. It is a D-Bus session service that:

- **Wraps Ollama**: All components communicate with the Brain via D-Bus; only the Brain talks to Ollama over HTTP. This provides a single point of model management, caching, and error handling.
- **Routes tasks to models**: The Brain maps different task types to different model tiers:
  - **Speed model** (e.g., `qwen3.5:0.8b`): Used for instant classifications — window routing, intent parsing.
  - **General model** (e.g., `qwen3.5:4b`): Used for chat, summarisation, everyday queries.
  - **Deep model** (e.g., `qwen3.5:9b`): Used for complex reasoning, code generation, deep analysis.
- **Profiles hardware**: On first launch, the [hardware_profiler.py](services/axon-brain/hardware_profiler.py) scans system RAM, GPU vendor (NVIDIA, AMD, Intel), and VRAM to recommend appropriate models for each tier.
- **Persists conversations**: Uses SQLite (`~/.axon/conversations.db`) to store chat history with full CRUD operations.
- **Streams tokens**: Supports both synchronous and streaming generation via D-Bus signals (`TokenGenerated`, `GenerationCompleted`).

| D-Bus Method | Signature | Purpose |
|-------------|-----------|---------|
| `GetStatus()` | `→ s` | JSON status: Ollama online, active models, config |
| `ListModels()` | `→ s` | JSON array of locally pulled models |
| `PullModel(name)` | `s → b` | Starts a background model download; `False` if it can't start. Emits `PullProgress(model, completed, total, status)`. The status is Ollama's own text, then `success` or `error: <reason>` last |
| `Generate(prompt, context, model, stream)` | `sssb → s` | Unified text generation |
| `CreateConversation(system_prompt, title)` | `ss → s` | Creates a new conversation, returns ID |
| `SendMessage(conv_id, message, context, model, stream)` | `ssssb → s` | Sends a message in a conversation |
| `ClassifyIntent(text)` | `s → s` | Classifies natural language into system actions |
| `ClassifyWindow(title, wm_class)` | `ss → s` | Routes a window to a named workspace |
| `ClassifyWindowDetailed(title, wm_class)` | `ss → s` | JSON `{space, confidence, source}`; the Shell asks the user when confidence is low |
| `ArchiveConversation(conv_id, archived)` | `sb → b` | Hides or restores a conversation in the AI panel list; `False` if it doesn't exist |
| `SearchMessages(query, limit)` | `si → s` | Finds past conversations by the words in their messages: JSON array of `{conversation_id, title, archived, role, snippet, timestamp}`, one per conversation, newest first |

**Requests don't block each other.** Methods that wait for a model (`Generate`, `SendMessage`, `Classify*`,
`GetEmbeddings`, and `Ask`/`Query`/`Retrieve` in the search service and `Execute` in the GUI agent) run in a
worker thread (`ServiceBase.run_in_worker`) and reply when it is done, so `CancelStream` or `Suspend` is answered at
once.

**Context length.** Every local request carries `num_ctx`, the same value the Brain trims the conversation to: 8192
tokens by default, less if the model has less. Set `local_context_tokens` in `~/.local/share/axon/config.toml` to change it; more
tokens need more memory.

### Axon Context (`org.axonos.Context`)

The Context Engine is an ambient intelligence service that aggregates user activity into a structured JSON snapshot:

- **Window tracking**: Monitors the active window title, WM class, and position via `Wnck`.
- **Workspace tracking**: Tracks the current named Space.
- **Clipboard hooks**: Optionally captures clipboard contents.
- **File scanning**: Detects open files in code editors by inspecting `/proc/*/fd`.
- **Terminal history**: Reads recent shell commands from history files.

| D-Bus Method | Signature | Purpose |
|-------------|-----------|---------|
| `GetActiveContext()` | `→ s` | Full JSON snapshot of current desktop state |
| `GetContextString()` | `→ s` | Pre-formatted, prompt-ready context string |
| `AddTask(title, due, priority, project)` | `ssis → s` | Adds a task to Today. `due` is a day in words, `YYYY-MM-DD` or empty; priority is 1 to 3. Returns JSON `{ok, message}` |
| `AddTaskLine(line)` | `s → s` | Adds a task typed as one line, such as `essay by friday #Biology !high`. Same reply |
| `ListTasks(limit)` | `i → s` | Open tasks as text, soonest first |

It also counts the minutes spent in the focused app while someone is at the computer or a video keeps the screen on.
Only the app's name and minutes are saved. `track_app_time` in `~/.config/axon-os/context.json`, or the switch in
Today, turns it off.

### Axon Search (`org.axonos.Search`)

Indexes PDFs, office documents, saved web pages, notes and code in Documents, Desktop, Projects, Notes, src and
scripts. PDF pages and slides are indexed one by one, so a source names its exact page. Files indexed while the
embedding model was missing or paused for a game get their vectors after a later scan, or as soon as the model has
been downloaded.

| D-Bus Method | Signature | Purpose |
|-------------|-----------|---------|
| `Ask(question, limit)` | `si → s` | Answers from the indexed files: JSON `{answer, citations}` or `{error, citations}`. A citation has `page` and `url` when known |
| `AskIn(question, limit, kind)` | `sis → s` | The same from one kind: `documents`, `web`, `notes` or `code`. Axon Files' "Ask" uses it |
| `SaveWebPage(address)` | `s → s` | Saves a page's text, or a PDF, to `Documents/Research/Web` |
| `SaveNote(title, text)` | `ss → s` | Saves a note to `Documents/Research/Notes` |

`Ask` and `AskIn` use `GenerateLocal` of the Brain, which never picks a cloud model, and the Brain's `ask_files` tool is
hidden from cloud models.

### Axon GUI Agent (`org.axonos.GuiAgent`)

| D-Bus Method | Signature | Purpose |
|-------------|-----------|---------|
| `Execute(instruction)` | `s → s` | Plans and applies desktop changes; the JSON report starts with `undo_id` (empty if no setting changed) |
| `Undo(undo_id)` | `s → s` | Puts back what one of the last 10 runs changed: JSON `{ok, restored, failed, kept}`. `kept` lists settings that were changed again since, which it leaves alone |
| `UndoLast()` | `→ s` | The same for the newest run |

## Spaces

Spaces are persistent, named workspaces with AI-powered window auto-routing. When a new window opens, the Shell extension calls `org.axonos.Brain.ClassifyWindow(title, wm_class)` to determine which Space it belongs to. The nine default spaces are:

| Space | Typical windows |
|-------|----------------|
| Code | VS Code, JetBrains, vim |
| Web | Firefox, Chrome |
| Chat | Discord, Telegram, Slack |
| Files | Nautilus, file managers |
| Media | VLC, Spotify, GIMP |
| Work | LibreOffice, Google Docs |
| Personal | Email, calendar |
| Terminal | Terminal emulators |
| Notes | Obsidian, Notion, text editors |

### Axon Shell (`org.axonos.Shell`)

The GNOME Shell extension owns this name on the session bus while it is enabled, at
`/org/axonos/Shell`.

| D-Bus Method | Signature | Purpose |
|-------------|-----------|---------|
| `SwitchToSpace(index)` | `i → ` | Switches to Space *index* (0-based), as Super+1…9 does |

## Translations

User-facing strings use the `axon-os` gettext domain. Python code marks them with
`_()` from `services/i18n.py` (`N_()` for constants that code compares); the Shell
extension uses `_t()` from `ui-logic.js`, which `extension.js` connects to the
extension's gettext. Both use `{name}` placeholders, so shared strings have one msgid.
`scripts/update-pot.sh` refreshes `po/axon-os.pot`, and `tests/test_po_template.py`
fails when a marked string is missing from it.

## Intent Bar

The Intent Bar (`apps/intent-bar/`) is a keyboard-driven command palette activated via `Super+Space`. It accepts natural-language intents and routes them through `org.axonos.Brain.ClassifyIntent()`:

- **Run command**: `{"action": "run_command", "command": "sudo apt update"}`
- **Open application**: `{"action": "open_app", "app": "firefox"}`
- **Default answer**: Plain text response displayed inline.

## AI Panel

The AI Panel (`apps/axon-ai-panel/`) is a persistent sidebar that provides a conversational interface. It:

- Calls `org.axonos.Brain.SendMessage()` with streaming enabled.
- Includes desktop context from `org.axonos.Context.GetContextString()` in every query.
- Maintains persistent conversation history via the Brain's SQLite store.

## Config Directory (`~/.axon/`)

| Path | Purpose |
|------|---------|
| `~/.local/share/axon/config.toml` | Model configuration (speed, general, deep model names) |
| `~/.local/share/axon/conversations.db` | SQLite database for chat history |
| `~/.axon/hardware_profile.json` | Cached hardware profiling results |
| `~/.axon/spaces.json` | Persisted Space state |
| `~/.axon/logs/` | Application and service debug logs |

## Data Flow

1. **User types in Intent Bar** → Intent Bar calls `Brain.ClassifyIntent(text)` over D-Bus.
2. **Brain receives request** → Routes to Speed model for fast classification → Returns JSON action or plain text.
3. **User opens AI Panel** → Panel calls `Context.GetContextString()` to gather desktop state → Calls `Brain.SendMessage()` with context + user message → Brain streams tokens back via `TokenGenerated` signal.
4. **User opens a new window** → Shell extension detects `window-created` signal → Calls `Brain.ClassifyWindow(title, wm_class)` → Moves window to the appropriate Space.
