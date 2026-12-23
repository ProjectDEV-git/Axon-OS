"""D-Bus proxy client for Intent Bar connecting to org.axonos.Brain."""

from __future__ import annotations

import json
import queue
import re
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import dbus
from dbus.mainloop.glib import DBusGMainLoop

# services/ is next to apps/ in the source tree and the package, and next to the
# app directories for install.sh.
for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services" / "ui_logic.py").is_file():
        if str(_base / "services") not in sys.path:
            sys.path.insert(0, str(_base / "services"))
        break
from ui_logic import PULL_DONE, pull_state

_ERROR_NOT_RUNNING: str = "[error] Axon Brain service is not reachable."

MAX_TOOL_SOURCES = 8
_ASK_PATH_RE = re.compile(r"^\[(/[^\]\n]+)\]$", re.MULTILINE)
_SEARCH_PATH_RE = re.compile(r"^(/[^:\n]+):", re.MULTILINE)
_UNDO_ID_RE = re.compile(r'^\{"undo_id": "([0-9a-f]{32})"')


def tool_sources(steps: list[dict[str, Any]]) -> list[str]:
    """File paths the agent looked at, from search_files/ask_files tool results.

    Deduplicated, in the order they were found, at most ``MAX_TOOL_SOURCES``.
    """
    out: list[str] = []
    for step in steps:
        result = str(step.get("result", ""))
        if result.startswith("error:"):
            continue
        name = step.get("name")
        if name == "ask_files":
            found = _ASK_PATH_RE.findall(result)
        elif name == "search_files":
            found = _SEARCH_PATH_RE.findall(result)
        else:
            continue
        for path in found:
            if path not in out:
                out.append(path)
    return out[:MAX_TOOL_SOURCES]


def undo_ids(steps: list[dict[str, Any]]) -> list[str]:
    """Undo ids of the desktop settings the agent changed, newest first."""
    out: list[str] = []
    for step in reversed(steps):
        if step.get("name") == "desktop_action":
            out += _UNDO_ID_RE.findall(str(step.get("result", "")))
    return out


class OllamaClient:
    """Proxy client that forwards calls to the org.axonos.Brain D-Bus service."""

    def __init__(
        self,
        base_url: str = "",
        model: str = "",
        timeout: float = 60.0,
    ) -> None:
        # Initialize DBus GLib integration if not already done
        DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SessionBus()
        try:
            self.brain = self.bus.get_object("org.axonos.Brain", "/org/axonos/Brain")
        except Exception:
            self.brain = None

        self.model = model
        self.q: queue.Queue[str | None] = queue.Queue()
        self.current_tx: str | None = None
        self._stream_lock: threading.Lock = threading.Lock()
        # Signals that arrive while a request is starting, before its id is known
        self._starting = False
        self._early: list[tuple[str, str, tuple[Any, ...]]] = []
        # Latest model download progress from the Brain, for the status view
        self.pull_progress: dict[str, Any] | None = None
        # Tool calls the agent made for the current/last message
        self.tool_steps: list[dict[str, Any]] = []

        # Register signal listeners
        self.bus.add_signal_receiver(
            self._on_token_generated,
            signal_name="TokenGenerated",
            dbus_interface="org.axonos.Brain",
        )
        self.bus.add_signal_receiver(
            self._on_generation_completed,
            signal_name="GenerationCompleted",
            dbus_interface="org.axonos.Brain",
        )
        self.bus.add_signal_receiver(
            self._on_tool_call,
            signal_name="ToolCall",
            dbus_interface="org.axonos.Brain",
        )
        self.bus.add_signal_receiver(
            self._on_pull_progress,
            signal_name="PullProgress",
            dbus_interface="org.axonos.Brain",
        )

    def _on_pull_progress(self, model: str, completed: int, total: int, status: str) -> None:
        self.pull_progress = (
            None
            if pull_state(str(status)) == PULL_DONE
            else {
                "model": str(model),
                "completed": int(completed),
                "total": int(total),
                "status": str(status),
            }
        )

    def search_stats(self) -> dict[str, Any] | None:
        """Semantic index stats from org.axonos.Search, or None. Blocking D-Bus call."""
        try:
            obj = self.bus.get_object("org.axonos.Search", "/org/axonos/Search")
            data = json.loads(obj.GetStats(dbus_interface="org.axonos.Search", timeout=3))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def _on_token_generated(self, transaction_id: str, token: str) -> None:
        self._dispatch("token", transaction_id, token)

    def _on_tool_call(self, transaction_id: str, step_json: str) -> None:
        self._dispatch("tool", transaction_id, step_json)

    def _on_generation_completed(self, transaction_id: str, success: bool, error_msg: str) -> None:
        self._dispatch("done", transaction_id, success, error_msg)

    def _dispatch(self, kind: str, transaction_id: str, *data: Any) -> None:
        """Handle a signal for the current request; keep it if the id isn't known yet.

        Signals arrive on the GLib thread while a worker thread is still waiting
        for the call that returns the transaction id. Dropping them there would
        lose the end of a request that failed at once, and the reader would wait
        forever.
        """
        with self._stream_lock:
            if self.current_tx and transaction_id == self.current_tx:
                self._handle(kind, data)
            elif self._starting:
                self._early.append((kind, str(transaction_id), data))

    def _handle(self, kind: str, data: tuple[Any, ...]) -> None:
        if kind == "token":
            self.q.put(data[0])
        elif kind == "tool":
            try:
                step = json.loads(str(data[0]))
            except ValueError:
                return
            if isinstance(step, dict):
                self.tool_steps.append(step)
        else:
            success, error_msg = data
            if not success:
                self.q.put(f"\n[error] {error_msg}")
            self.q.put(None)  # Sentinel to stop generator

    def _begin_stream(self) -> None:
        """Forget the previous request and start keeping early signals."""
        with self._stream_lock:
            while not self.q.empty():
                self.q.get_nowait()
            self._early.clear()
            self._starting = True

    def _read_stream(self, transaction_id: str) -> Iterator[str]:
        """Yield the tokens of *transaction_id*, early ones included, until it ends."""
        with self._stream_lock:
            self.current_tx = transaction_id
            self._starting = False
            for kind, tx, data in self._early:
                if tx == transaction_id:
                    self._handle(kind, data)
            self._early.clear()
        while True:
            token = self.q.get()
            if token is None:
                return
            yield token

    def _end_stream(self) -> None:
        with self._stream_lock:
            self.current_tx = None
            self._starting = False
            self._early.clear()

    def _get_brain(self) -> Any:
        if self.brain is None:
            try:
                self.brain = self.bus.get_object("org.axonos.Brain", "/org/axonos/Brain")
            except Exception as e:
                raise RuntimeError("org.axonos.Brain service is offline or unreachable.") from e
        return self.brain

    # ------------------------------------------------------------------
    # Health / discovery
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        """Return True when the Ollama daemon and Brain service are running."""
        try:
            brain = self._get_brain()
            status_json = brain.GetStatus()
            status = json.loads(status_json)
            return status.get("ollama_online", False)
        except Exception:
            return False

    def list_models(self) -> list[str]:
        """Return every usable model: local Ollama names and ``@provider/model`` refs."""
        try:
            brain = self._get_brain()
            data = json.loads(brain.ListAllModels(False))
            ids = [m["id"] for m in data.get("models", [])]
            if ids:
                return ids
        except Exception:
            pass  # older Brain without providers: fall back to Ollama only
        try:
            brain = self._get_brain()
            models_json = brain.ListModels()
            models = json.loads(models_json)
            return [m["name"] for m in models]
        except Exception:
            return []

    def routing_info(self) -> tuple[list[dict[str, Any]] | None, dict[str, str]]:
        """Providers and per-tier models, for the local/cloud indicator.

        Blocking D-Bus calls; run off the GTK thread. Returns ``(None, {})``
        pieces that could not be read, so callers never guess "local".
        """
        providers: list[dict[str, Any]] | None = None
        tiers: dict[str, str] = {}
        try:
            providers = list(json.loads(self._get_brain().ListProviders()).get("providers", []))
        except Exception:
            providers = None
        try:
            tiers = {
                str(k): str(v) for k, v in json.loads(self._get_brain().GetModelSettings()).items()
            }
        except Exception:
            tiers = {}
        return providers, tiers

    # ------------------------------------------------------------------
    # Generate (single-turn completion)
    # ------------------------------------------------------------------

    def generate(self, prompt: str, system: str = "") -> str:
        """Return a complete response for *prompt* (non-streaming)."""
        try:
            brain = self._get_brain()
            return str(brain.Generate(prompt, system, self.model, False))
        except Exception as exc:
            return f"[error] {exc}"

    def generate_stream(self, prompt: str, system: str = "") -> Iterator[str]:
        """Yield response tokens for *prompt* one by one (streaming) via D-Bus."""
        try:
            brain = self._get_brain()
            self._begin_stream()
            tx = str(brain.Generate(prompt, system, self.model, True))
            if tx.startswith("{"):  # refused: a JSON error instead of an id
                yield f"\n[error] {json.loads(tx).get('error', tx)}"
                return
            yield from self._read_stream(tx)
        except Exception as exc:
            yield f"\n[error] {exc}"
        finally:
            self._end_stream()

    # ------------------------------------------------------------------
    # Chat (multi-turn)
    # ------------------------------------------------------------------

    def create_conversation(self, system_prompt: str = "", title: str = "") -> str:
        """Create a new conversation session and return its ID."""
        try:
            brain = self._get_brain()
            return str(brain.CreateConversation(system_prompt, title))
        except Exception:
            import uuid

            return str(uuid.uuid4())

    def list_conversations(self) -> list[dict[str, Any]]:
        """List all conversation sessions."""
        try:
            brain = self._get_brain()
            convs_json = brain.ListConversations()
            return list(json.loads(convs_json))
        except Exception:
            return []

    def search_conversations(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Conversations with a message containing *query*. Blocking D-Bus call."""
        try:
            found = json.loads(str(self._get_brain().SearchMessages(query, dbus.Int32(limit))))
        except Exception:
            return []
        return found if isinstance(found, list) else []

    def undo_action(self, undo_id: str) -> dict[str, Any]:
        """Undo one desktop action of the AI; the GUI agent's report. Blocking D-Bus call."""
        try:
            obj = self.bus.get_object("org.axonos.GuiAgent", "/org/axonos/GuiAgent")
            report = json.loads(
                str(obj.Undo(undo_id, dbus_interface="org.axonos.GuiAgent", timeout=60))
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return report if isinstance(report, dict) else {"ok": False}

    def get_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        """Retrieve all messages in a conversation."""
        try:
            brain = self._get_brain()
            msgs_json = brain.GetMessages(conversation_id)
            return list(json.loads(msgs_json))
        except Exception:
            return []

    def rename_conversation(self, conversation_id: str, title: str) -> bool:
        """Change a conversation's title. Blocking D-Bus call."""
        try:
            return bool(self._get_brain().UpdateTitle(conversation_id, title))
        except Exception:
            return False

    def archive_conversation(self, conversation_id: str, archived: bool) -> bool:
        """Archive or restore a conversation. Blocking D-Bus call."""
        try:
            return bool(self._get_brain().ArchiveConversation(conversation_id, archived))
        except Exception:
            return False

    def delete_conversation(self, conversation_id: str) -> None:
        """Delete a conversation session."""
        try:
            brain = self._get_brain()
            brain.DeleteConversation(conversation_id)
        except Exception:
            pass

    def cancel(self) -> None:
        """Stop the running stream: tell the Brain and unblock the reader.

        Blocking D-Bus call; run it off the GTK thread.
        """
        tx = self.current_tx
        if not tx:
            return
        try:
            self._get_brain().CancelStream(tx)
        except Exception:
            pass  # the sentinel below still ends the local generator
        if self.current_tx == tx:
            self.q.put(None)

    def send_message_stream(
        self,
        conversation_id: str,
        message: str,
        model: str = "",
        ctx: str = "",
        agent: bool = True,
    ) -> Iterator[str]:
        """Send a message to a conversation and yield response tokens via D-Bus.

        With ``agent`` the Brain may use tools (file search, calculator,
        memory, desktop settings) before answering; older Brains without
        SendMessageAgent fall back to plain chat.
        """
        try:
            brain = self._get_brain()
            self.tool_steps = []
            self._begin_stream()

            # Start the stream and get its transaction ID
            tx = ""
            if agent:
                try:
                    tx = str(brain.SendMessageAgent(conversation_id, message, ctx, model))
                except dbus.exceptions.DBusException as exc:
                    # Only a Brain without the agent API: after any other error the
                    # message may already be saved, and sending again would repeat it
                    if exc.get_dbus_name() != "org.freedesktop.DBus.Error.UnknownMethod":
                        raise
            if not tx:
                tx = str(brain.SendMessage(conversation_id, message, ctx, model, True))
            if tx.startswith("{"):  # refused: a JSON error instead of an id
                yield f"\n[error] {json.loads(tx).get('error', tx)}"
                return
            yield from self._read_stream(tx)
        except Exception as exc:
            yield f"\n[error] {exc}"
        finally:
            self._end_stream()

    # ------------------------------------------------------------------
    # Long-term memory (blocking D-Bus calls: run them off the GTK thread)
    # ------------------------------------------------------------------

    def list_memories(self) -> list[dict[str, Any]]:
        """Facts the AI remembers about the user, newest first."""
        try:
            data = json.loads(str(self._get_brain().ListMemories()))
        except Exception:
            return []
        return data if isinstance(data, list) else []

    def add_memory(self, text: str) -> bool:
        try:
            return int(self._get_brain().AddMemory(text)) >= 0
        except Exception:
            return False

    def forget_memory(self, fact_id: int) -> bool:
        try:
            return bool(self._get_brain().ForgetMemory(dbus.Int64(fact_id)))
        except Exception:
            return False

    def clear_memories(self) -> bool:
        try:
            return bool(self._get_brain().ClearMemories())
        except Exception:
            return False

    def chat(self, messages: list[dict[str, Any]], system: str = "") -> str:
        """Return a complete assistant reply for *messages* (non-streaming)."""
        prompt = messages[-1].get("content", "") if messages else ""
        return self.generate(prompt, system)

    def chat_stream(self, messages: list[dict[str, Any]], system: str = "") -> Iterator[str]:
        """Yield assistant reply tokens for *messages* one by one (streaming)."""
        prompt = messages[-1].get("content", "") if messages else ""
        return self.generate_stream(prompt, system)

    # ------------------------------------------------------------------
    # Resource management
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Unregister D-Bus signal receivers."""
        try:
            self.bus.remove_signal_receiver(
                self._on_token_generated,
                signal_name="TokenGenerated",
                dbus_interface="org.axonos.Brain",
            )
        except Exception:
            pass
        try:
            self.bus.remove_signal_receiver(
                self._on_tool_call,
                signal_name="ToolCall",
                dbus_interface="org.axonos.Brain",
            )
        except Exception:
            pass
        try:
            self.bus.remove_signal_receiver(
                self._on_generation_completed,
                signal_name="GenerationCompleted",
                dbus_interface="org.axonos.Brain",
            )
        except Exception:
            pass

    def __enter__(self) -> OllamaClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
