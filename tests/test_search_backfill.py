"""Files indexed without an embedding model get their vectors later."""

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from services.axon_search import search_service as ss
from tests.test_search_service import _make_service

pytest.importorskip("sqlite_vec")

DIM = 128


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "index.db"))
    monkeypatch.setattr(ss, "HAVE_SQLITE_VEC", True)
    conn = ss.open_db()
    try:
        ss.vec_table_ready(conn, dim=DIM)
        conn.execute("SELECT count(*) FROM vec_chunks")
    except Exception:
        pytest.skip("this Python can't load SQLite extensions")
    conn.execute("DROP TABLE vec_chunks")
    conn.execute("DELETE FROM meta")
    conn.commit()
    yield conn
    conn.close()


class Model:
    """An embedding model that can be missing, or fail on some texts."""

    def __init__(self, up=True, bad=()):
        self.up, self.bad, self.calls = up, bad, 0

    def __call__(self, text):
        self.calls += 1
        if not self.up or any(b in text for b in self.bad):
            return None
        return [0.5] * DIM


def _service(model):
    svc = _make_service()
    svc._lock = threading.Lock()
    svc._running = threading.Event()
    svc._running.set()
    svc._embed = model
    return svc


def _scan(svc, tmp_path, files):
    paths = []
    for name, text in files.items():
        p = tmp_path / name
        if not p.exists():
            p.write_text(text)
        paths.append(str(p))
    with patch.object(ss.indexer, "iter_candidate_files", return_value=paths):
        svc._scan_once()


def _vectors(db):
    return db.execute("SELECT count(*) FROM vec_chunks").fetchone()[0]


FILES = {"a.md": "alpha", "b.md": "beta", "c.md": "gamma"}


def test_vectors_are_added_once_the_model_is_there(db, tmp_path):
    model = Model(up=False)
    svc = _service(model)
    _scan(svc, tmp_path, FILES)
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 3
    assert not ss.vec_table_ready(db)
    assert model.calls == 2  # one chunk and one test text, not one try per file

    model.up = True
    _scan(svc, tmp_path, FILES)  # the files did not change
    assert _vectors(db) == 3
    assert svc._stats["vector_backend"]

    model.calls = 0
    _scan(svc, tmp_path, FILES)
    assert model.calls == 0  # nothing left to do


def test_one_chunk_the_model_refuses_does_not_stop_the_others(db, tmp_path):
    _scan(_service(Model(bad=["alpha"])), tmp_path, FILES)
    assert _vectors(db) == 2


def test_backfill_stops_when_a_game_starts(db, tmp_path):
    svc = _service(Model(up=False))
    _scan(svc, tmp_path, FILES)
    svc._embeddings_up = True
    svc._embed = Model()
    svc._running.clear()
    assert svc._add_missing_vectors(db) == 0


def test_a_finished_model_download_starts_a_scan():
    svc = _make_service()
    svc._on_pull_progress("other-model", 1, 1, "success")
    svc._on_pull_progress(ss.EMBED_MODEL, 1, 1, "verifying sha256 digest")
    svc._rescan_event.set.assert_not_called()
    svc._on_pull_progress(ss.EMBED_MODEL, 0, 0, "success")
    svc._rescan_event.set.assert_called_once()


def test_a_failed_download_is_tried_again_and_games_are_left_alone():
    svc = _make_service()
    brain = MagicMock()
    with patch.object(svc, "_brain", return_value=brain):
        brain.GetEmbeddings.return_value = json.dumps(
            {"error": "Game mode is on. AI is paused to keep your game smooth."}
        )
        assert svc._embed("x") is None
        brain.PullModel.assert_not_called()

        brain.GetEmbeddings.return_value = json.dumps({"error": "model not found"})
        svc._embed("x")
        svc._embed("x")
        brain.PullModel.assert_called_once()
        svc._on_pull_progress(ss.EMBED_MODEL, 0, 0, "error: offline")
        svc._embed("x")
        assert brain.PullModel.call_count == 2


def test_turning_downloads_off_removes_them_from_the_index(db, tmp_path, monkeypatch):
    settings = tmp_path / "context.json"
    monkeypatch.setattr(ss.context_settings, "CONFIG_PATH", settings)
    monkeypatch.setattr(ss.Path, "home", lambda: tmp_path)
    assert "Downloads" not in ss.index_roots()
    for folder in ("Downloads", "Documents"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.md").write_text("alpha")
    svc = _service(Model())

    def indexed():
        svc._scan_once()
        return {r[0].split("/")[-2] for r in db.execute("SELECT path FROM chunks")}

    ss.context_settings.set_switch("index_downloads", True, settings)
    assert indexed() == {"Downloads", "Documents"}
    ss.context_settings.set_switch("index_downloads", False, settings)
    assert indexed() == {"Documents"}
