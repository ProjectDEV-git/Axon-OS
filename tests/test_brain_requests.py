"""How the Brain answers requests: replies from workers, streams that always end,
context size sent to Ollama, and what gets stored."""

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from services.axon_brain import brain_service as bs
from services.axon_brain.brain_service import BrainService
from services.axon_brain.context_window import context_budget, estimate_tokens, local_num_ctx
from services.axon_brain.conversation_store import ConversationStore

WAIT = 5.0


@pytest.fixture
def idle():
    """GLib.idle_add that calls back at once, in the calling thread."""

    def run(fn, *args):
        fn(*args)
        return 1

    with patch("service_base.GLib.idle_add", run), patch.object(bs.GLib, "idle_add", run):
        yield


@pytest.fixture
def brain(tmp_path, idle):
    service = BrainService.__new__(BrainService)
    service.config = {
        "speed_model": "llama3.2:1b",
        "general_model": "qwen2.5:7b",
        "deep_model": "qwen2.5:14b",
        "auto_context": False,
    }
    service._config_lock = threading.RLock()
    service._streams_lock = threading.Lock()
    service._active_streams = {}
    service._token_buffer = MagicMock()
    service._installed_models = MagicMock(return_value=["llama3.2:1b", "qwen2.5:7b"])
    service.store = ConversationStore(str(tmp_path / "c.db"))
    service.router = MagicMock()
    service.router.select_model.return_value = ("qwen2.5:7b", "test")
    service.router.get_model_for_intent.return_value = "llama3.2:1b"
    service.done = threading.Event()
    service.completed = []

    def completed(tx_id, success, error):
        service.completed.append((tx_id, success, error))
        service.done.set()

    service.GenerationCompleted = completed
    service.ToolCall = MagicMock()
    yield service
    service.store.close_all()


def _response(body):
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.status = 200
    resp.read.return_value = json.dumps(body).encode()
    return resp


class TestRepliesFromWorkers:
    """A slow model must not block the main loop, which also serves CancelStream."""

    @pytest.mark.parametrize(
        ("call", "helper"),
        [
            (lambda b, **k: b.Generate("hi", "", "", False, **k), "_generate"),
            (lambda b, **k: b.SendMessage("c", "hi", "", "", False, **k), "_send_message"),
            (lambda b, **k: b.GetEmbeddings("hi", "", **k), "_get_embeddings"),
            (lambda b, **k: b.ClassifyIntent("hi", **k), "_classify_intent"),
            (lambda b, **k: b.ClassifyWindow("t", "c", **k), "_classify_window"),
            (lambda b, **k: b.ClassifyWindowDetailed("t", "c", **k), "_classify_window_detailed"),
        ],
    )
    def test_the_call_returns_before_the_model_answers(self, brain, call, helper):
        release, replied, replies = threading.Event(), threading.Event(), []

        def slow(*_args):
            release.wait(WAIT)
            return "answer"

        def ok(value):
            replies.append(value)
            replied.set()

        with patch.object(brain, helper, slow):
            call(brain, ok=ok, err=MagicMock())
            assert replies == []  # still waiting, and we have control again
            release.set()
            assert replied.wait(WAIT)
        assert replies == ["answer"]

    def test_an_error_reaches_the_caller(self, brain):
        failed, errors = threading.Event(), []

        def err(exc):
            errors.append(exc)
            failed.set()

        def boom():
            raise RuntimeError("no")

        brain.run_in_worker(boom, MagicMock(), err)
        assert failed.wait(WAIT)
        assert str(errors[0]) == "no"

    def test_a_stream_id_is_sent_before_any_signal(self, brain):
        order = []
        real = brain._start_stream

        def start(*args):
            tx = real(*args)
            order.append("started")
            return tx

        with (
            patch.object(brain, "_start_stream", start),
            patch.object(brain, "_do_generate_stream", lambda *_a: None),
        ):
            main = threading.current_thread()
            brain.Generate(
                "hi",
                "",
                "",
                True,
                ok=lambda _tx: order.append(threading.current_thread() is main),
                err=MagicMock(),
            )
        assert order == ["started", True]

    def test_worker_threads_leave_no_connections_open(self, brain):
        before = len(brain.store._all_connections)
        for i in range(5):
            brain.spawn_worker(brain.store.add_message, "c", "user", str(i)).join(WAIT)
        assert len(brain.store.get_messages("c")) == 5
        assert len(brain.store._all_connections) == before


class TestStreamsAlwaysEnd:
    @pytest.mark.parametrize("agent", [False, True])
    def test_a_failure_before_the_first_token_ends_the_stream(self, brain, agent):
        brain.tools = MagicMock()
        brain.tools.describe_for_prompt.return_value = ""
        with patch.object(brain, "_chat_messages", side_effect=RuntimeError("disk full")):
            tx = (
                brain.SendMessageAgent("c", "hi", "", "")
                if agent
                else brain.SendMessage("c", "hi", "", "", True)
            )
            assert brain.done.wait(WAIT)
        assert brain.completed == [(tx, False, "The AI request failed")]
        assert brain._active_streams == {}


class TestContextSize:
    def test_num_ctx_is_the_size_the_history_was_cut_to(self, brain):
        assert local_num_ctx("qwen2.5:7b", brain.config) == 8192
        assert context_budget("qwen2.5:7b", False, brain.config) == 8192

    def test_config_and_model_limits(self):
        assert local_num_ctx("qwen2.5:7b", {"local_context_tokens": 16384}) == 16384
        assert local_num_ctx("qwen2.5:7b", {"local_context_tokens": 99_999}) == 32_768
        assert local_num_ctx("phi3:mini", {}) == 4096
        assert local_num_ctx("qwen2.5:7b", {"local_context_tokens": "junk"}) == 8192
        assert context_budget("claude-x", True, {}) == 32_768

    def test_every_request_for_a_model_asks_for_the_same_size(self, brain):
        sent = []

        def post(_url, payload, **_kw):
            sent.append(payload)
            return _response({"response": "x", "message": {"content": "x"}})

        with patch.object(brain, "_http_post", post):
            brain._complete("qwen2.5:7b", "sys", "hi", temperature=0.1)
            brain._complete_messages("qwen2.5:7b", [{"role": "user", "content": "hi"}])
            list(brain._ollama_stream("/api/chat", {"model": "qwen2.5:7b"}, lambda _c: ""))
            brain._gate = MagicMock(suspended=False)
            brain.config["speed_model"] = "qwen2.5:7b"
            brain._warm_up_ollama(0)
        assert [p["options"]["num_ctx"] for p in sent] == [8192] * 4
        assert sent[0]["options"]["temperature"] == 0.1

    def test_thai_text_is_not_counted_like_english(self):
        assert estimate_tokens("สวัสดี" * 100) >= 600


class TestStoredMessages:
    def test_an_error_is_returned_but_not_stored(self, brain):
        with patch.object(brain, "_complete_messages", side_effect=OSError("down")):
            reply = brain.SendMessage("c", "hi", "", "", False)
        assert reply.startswith("[Error:")
        assert [m["role"] for m in brain.store.get_messages("c")] == ["user"]

    def test_a_reply_is_stored(self, brain):
        with patch.object(brain, "_complete_messages", return_value="hello"):
            assert brain.SendMessage("c", "hi", "", "", False) == "hello"
        assert [m["content"] for m in brain.store.get_messages("c")] == ["hi", "hello"]

    @pytest.mark.parametrize("message", ["", "  ", "x" * 24_001])
    def test_empty_and_oversized_messages_are_refused(self, brain, message):
        for reply in (
            brain.SendMessage("c", message, "", "", True),
            brain.SendMessageAgent("c", message, "", ""),
        ):
            assert "error" in json.loads(reply)
        assert brain.store.get_messages("c") == []


class TestModelDownload:
    def _pull(self, brain, lines):
        seen = []
        brain.PullProgress = lambda *a: seen.append(a[3])
        resp = _response({})
        resp.__iter__.return_value = iter(json.dumps(line).encode() for line in lines)
        with patch.object(brain, "_http_post", return_value=resp):
            brain._do_pull_model("m")
        return seen

    def test_success_is_the_last_status(self, brain):
        assert self._pull(brain, [{"status": "pulling"}, {"status": "success"}])[-1] == "success"

    def test_an_error_inside_the_stream_is_reported(self, brain):
        seen = self._pull(brain, [{"status": "pulling"}, {"error": "no space left on device"}])
        assert seen == ["pulling", "error: no space left on device"]

    def test_a_download_that_just_stops_is_a_failure(self, brain):
        assert self._pull(brain, [{"status": "pulling"}])[-1].startswith("error: ")

    def test_ollama_not_running(self, brain):
        seen = []
        brain.PullProgress = lambda *a: seen.append(a[3])
        with patch.object(brain, "_http_post", side_effect=ConnectionRefusedError()):
            brain._do_pull_model("m")
        assert len(seen) == 1 and "Ollama is not running" in seen[0]


class TestToolSteps:
    def test_long_non_latin_results_stay_valid_json(self):
        step = {"name": "ask_files", "arguments": {"q": "x"}, "result": "ก" * 2000}
        assert json.loads(bs._tool_step_json(step)) == step

    def test_oversized_steps_are_shortened_not_broken(self):
        step = {"name": "x", "arguments": {"q": "y" * 50_000}, "result": "z" * 9000}
        out = json.loads(bs._tool_step_json(step))
        assert out["name"] == "x" and len(out["result"]) == 2000

    def test_desktop_action_waits_for_every_planning_round(self):
        from services.axon_brain import agent_actions

        with patch.object(agent_actions, "_call", return_value="{}") as call:
            agent_actions._desktop_action({"instruction": "dark mode"})
        assert call.call_args.kwargs["timeout"] >= 180
