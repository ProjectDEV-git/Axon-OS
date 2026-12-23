"""Welcome wizard: what the model download shows while it runs, fails and ends."""

import pytest

from tests.gtk_helpers import ThreadRecorder, load_module, pump, require_gtk

Gtk, Adw, GLib = require_gtk()
pytest.importorskip("dbus", reason="Requires dbus-python")

MODEL = "llama3.2:1b"


@pytest.fixture
def window(monkeypatch):
    module = load_module("axon_welcome_window", "apps/axon-welcome/ui/welcome.py")
    monkeypatch.setattr(module.WelcomeWindow, "_connect_brain", lambda self: None)
    monkeypatch.setattr(module, "hardware_profiler", None)
    win = module.WelcomeWindow(None)
    win._downloading_model = MODEL
    win._pull_btn.set_sensitive(False)
    win._progress_box.set_visible(True)
    win.module = module
    yield win
    win.destroy()


def _progress(win, completed, total, status):
    win._on_pull_progress(MODEL, completed, total, status)
    pump(GLib)


@pytest.mark.parametrize("status", ["verifying sha256 digest", "writing manifest"])
def test_not_ready_before_the_download_is_complete(window, status):
    _progress(window, 0, 0, status)
    assert not window._pull_btn.get_sensitive()
    assert window._downloading_model == MODEL


def test_a_finished_layer_is_not_a_finished_model(window):
    _progress(window, 100, 100, "pulling 74701a8c35f6")
    assert window._downloading_model == MODEL


def test_success(window):
    _progress(window, 0, 0, "success")
    assert "Ready" in window._pull_btn.get_label()
    assert window._pull_btn.get_sensitive()
    assert not window._progress_box.get_visible()


def test_failure_shows_the_reason_and_allows_a_retry(window):
    _progress(window, 0, 0, "error: no space left on device")
    assert window._pull_btn.get_sensitive()
    assert "Retry" in window._pull_btn.get_label()
    assert "no space left on device" in window._progress_lbl.get_text()
    assert window._progress_box.get_visible()


class RefusingBrain:
    def PullModel(self, _model, dbus_interface=None):
        return False


def test_a_refused_model_does_not_leave_the_button_stuck(window, monkeypatch):
    window.brain = RefusingBrain()
    monkeypatch.setattr(window, "_ensure_ollama", lambda: True)
    threads = ThreadRecorder(window.module, monkeypatch)
    window._pull_btn.emit("clicked")
    assert not window._pull_btn.get_sensitive()
    threads.join()
    pump(GLib)
    assert window._pull_btn.get_sensitive()
