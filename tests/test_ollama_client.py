"""The apps' D-Bus client for the Brain: signals that race with the reply."""

import importlib.util
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

dbus = pytest.importorskip("dbus")

_PATH = Path(__file__).resolve().parent.parent / "apps" / "intent-bar" / "ollama_client.py"


@pytest.fixture
def client(monkeypatch):
    spec = importlib.util.spec_from_file_location("ollama_client_under_test", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "DBusGMainLoop", MagicMock())
    monkeypatch.setattr(module.dbus, "SessionBus", MagicMock())
    c = module.OllamaClient()
    brain = MagicMock()
    c._get_brain = lambda: brain
    c.fake_brain = brain
    return c


def _collect(iterator):
    """Read *iterator* in a thread, so a lost end marker fails instead of hanging."""
    out = []
    t = threading.Thread(target=lambda: out.extend(iterator), daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "the reader never finished"
    return out


def test_signals_before_the_reply_are_kept(client):
    def send(*_args):
        client._on_token_generated("other", "not mine")
        client._on_token_generated("tx1", "Hel")
        client._on_tool_call("tx1", '{"name": "calculate"}')
        client._on_token_generated("tx1", "lo")
        client._on_generation_completed("tx1", True, "")
        return "tx1"

    client.fake_brain.SendMessageAgent.side_effect = send
    assert _collect(client.send_message_stream("c", "hi")) == ["Hel", "lo"]
    assert client.tool_steps == [{"name": "calculate"}]


def test_a_failure_before_the_reply_ends_the_stream(client):
    def send(*_args):
        client._on_generation_completed("tx1", False, "Game mode is on")
        return "tx1"

    client.fake_brain.Generate.side_effect = send
    assert _collect(client.generate_stream("hi")) == ["\n[error] Game mode is on"]


def test_signals_without_a_request_are_dropped(client):
    client._on_token_generated("tx1", "late")
    assert client.q.empty() and client._early == []


def test_a_refused_message_is_an_error(client):
    client.fake_brain.SendMessageAgent.return_value = '{"error": "the message is too long"}'
    assert _collect(client.send_message_stream("c", "x")) == ["\n[error] the message is too long"]


def _dbus_error(name):
    return dbus.exceptions.DBusException("failed", name=name)


def test_only_an_old_brain_falls_back_to_plain_chat(client):
    brain = client.fake_brain
    brain.SendMessageAgent.side_effect = _dbus_error("org.freedesktop.DBus.Error.NoReply")
    assert "[error]" in "".join(_collect(client.send_message_stream("c", "hi")))
    brain.SendMessage.assert_not_called()  # it would store the message twice

    def send(*_args):
        client._on_generation_completed("tx2", True, "")
        return "tx2"

    brain.SendMessageAgent.side_effect = _dbus_error("org.freedesktop.DBus.Error.UnknownMethod")
    brain.SendMessage.side_effect = send
    assert _collect(client.send_message_stream("c", "hi")) == []
    brain.SendMessage.assert_called_once()


def test_download_status_clears_only_on_success(client):
    client._on_pull_progress("m", 100, 100, "pulling layer 1")
    assert client.pull_progress is not None
    client._on_pull_progress("m", 0, 0, "error: offline")
    assert client.pull_progress["status"] == "error: offline"
    client._on_pull_progress("m", 0, 0, "success")
    assert client.pull_progress is None
