#!/usr/bin/env python3
"""Axon Semantic Search — ambient vector index over the user's files.

Exposes org.axonos.Search on the session bus. Files under a few home
directories are chunked, embedded through org.axonos.Brain.GetEmbeddings
(Ollama `nomic-embed-text`), and stored in a sqlite-vec virtual table at
~/.axon/semantic-index.db. When embeddings are unavailable (Ollama offline,
model not pulled, sqlite-vec missing) queries fall back to SQLite FTS5
keyword search so the Intent Bar always gets an answer.
"""

import json
import logging
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import dbus
import dbus.mainloop.glib
import dbus.service

_parent = str(Path(__file__).resolve().parent.parent)
if _parent not in sys.path:
    sys.path.insert(0, _parent)
import context_settings
from _log_helper import resolve_logger as configure_app_logger
from constants import AXON_DIR, EMBED_MODEL, RESCAN_INTERVAL, SEMANTIC_INDEX_DB
from i18n import _
from service_utils import rate_limited
from ui_logic import PULL_DONE, PULL_FAILED, is_game_mode_error, pull_state, split_error

_this = str(Path(__file__).resolve().parent)
if _this not in sys.path:
    sys.path.insert(0, _this)
import indexer
import rag
import research
from service_base import ServiceBase

log = configure_app_logger("axon-search", level=logging.INFO)

# Standard embedding dimensions used by Ollama models (nomic-embed-text = 768,
# all-minilm = 384, mxbai-embed-large = 1024, etc.).  128 is used by some
# distilled models.  The vec0 table is created once for a fixed dimension, so
# only these known sizes are accepted to prevent dimension-injection via the
# Brain embedding response.
_ALLOWED_VEC_DIMS = frozenset({128, 256, 384, 512, 768, 1024, 1536})

DB_PATH = SEMANTIC_INDEX_DB

try:
    import sqlite_vec

    HAVE_SQLITE_VEC = True
except ImportError:
    HAVE_SQLITE_VEC = False


def index_roots() -> tuple[str, ...]:
    """Return the home folders to index; Downloads only if the user turned it on.

    shortcut: folders are watched from service start, so a Downloads folder turned on
    later is followed by the periodic rescan until then; reschedule the observer if
    that is too slow.
    """
    if context_settings.switch_on("index_downloads", default=False):
        return (*indexer.DEFAULT_ROOTS, "Downloads")
    return indexer.DEFAULT_ROOTS


def open_db():
    """Open (and migrate) the index database. One connection per thread."""
    AXON_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    if HAVE_SQLITE_VEC:
        try:
            db.enable_load_extension(True)
            sqlite_vec.load(db)
            db.enable_load_extension(False)
        except Exception:
            pass
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS chunks ("
        " id INTEGER PRIMARY KEY,"
        " path TEXT NOT NULL,"
        " mtime REAL NOT NULL,"
        " chunk_idx INTEGER NOT NULL,"
        " text TEXT NOT NULL)"
    )
    if "page" not in {row[1] for row in db.execute("PRAGMA table_info(chunks)")}:
        db.execute("ALTER TABLE chunks ADD COLUMN page INTEGER NOT NULL DEFAULT 0")
        db.execute("UPDATE chunks SET mtime = 0 WHERE path LIKE '%.html'")
    db.execute("CREATE TABLE IF NOT EXISTS textless (path TEXT PRIMARY KEY, mtime REAL NOT NULL)")
    if (
        shutil.which("tesseract")
        and not db.execute("SELECT 1 FROM meta WHERE key = 'scans_read'").fetchone()
    ):
        db.execute("DELETE FROM textless")
        db.execute("INSERT INTO meta VALUES ('scans_read', '1')")
    db.create_function("kind_of", 1, indexer.kind_of, deterministic=True)
    db.execute("CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path)")
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS fts_chunks"
        " USING fts5(text, content='chunks', content_rowid='id')"
    )
    db.commit()
    return db


def vec_table_ready(db, dim=None):
    """Ensure the vec0 table exists; created lazily once the dim is known."""
    row = db.execute("SELECT value FROM meta WHERE key='vec_dim'").fetchone()
    if row:
        return True
    if dim is None:
        return False
    if int(dim) not in _ALLOWED_VEC_DIMS:
        log.warning("Rejected unsupported vec dim %s (allowed: %s)", dim, sorted(_ALLOWED_VEC_DIMS))
        return False
    try:
        db.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(embedding float[{int(dim)}])"
        )
        db.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('vec_dim', ?)",
            (str(int(dim)),),
        )
        db.commit()
        return True
    except sqlite3.OperationalError:
        return False


class SearchService(ServiceBase):
    BUS_NAME = "org.axonos.Search"
    OBJECT_PATH = "/org/axonos/Search"
    SERVICE_NAME = "axon-search"

    def _setup(self):
        self._lock = threading.Lock()
        self._stats = {
            "files": 0,
            "chunks": 0,
            "vector_backend": False,
            "last_scan": 0.0,
            "indexing": False,
            "paused": False,
        }
        self._rescan_event = threading.Event()
        # Cleared while game mode has indexing paused
        self._running = threading.Event()
        self._running.set()
        self._pull_attempted = False
        self.session_bus.add_signal_receiver(
            self._on_pull_progress,
            signal_name="PullProgress",
            dbus_interface="org.axonos.Brain",
        )
        threading.Thread(target=self._index_loop, daemon=True).start()
        # Start the watchdog watcher (falls back to polling watcher if watchdog is not available)
        self._start_watchdog()

    # ------------------------------------------------------------------
    # Brain helpers
    # ------------------------------------------------------------------

    def _brain(self):
        try:
            obj = self.session_bus.get_object("org.axonos.Brain", "/org/axonos/Brain")
            return dbus.Interface(obj, "org.axonos.Brain")
        except dbus.exceptions.DBusException:
            return None

    def _embed(self, text):
        """Return an embedding vector (list[float]) or None."""
        brain = self._brain()
        if brain is None:
            return None
        try:
            raw = brain.GetEmbeddings(text, EMBED_MODEL, timeout=30)
            vec = json.loads(raw)
            if isinstance(vec, list) and vec and isinstance(vec[0], (int, float)):
                return vec
            # Brain returned {"error": ...} — try pulling the model once, but
            # don't start a download while a game has the AI paused.
            if not self._pull_attempted and not is_game_mode_error(str(raw)):
                self._pull_attempted = True
                try:
                    brain.PullModel(EMBED_MODEL)
                except dbus.exceptions.DBusException:
                    pass
        except (dbus.exceptions.DBusException, ValueError):
            pass
        return None

    def _on_pull_progress(self, model, _completed, _total, status):
        """Index again once the embedding model is there; allow a new try if it failed."""
        if str(model) != EMBED_MODEL:
            return
        state = pull_state(str(status))
        if state == PULL_DONE:
            self._rescan_event.set()
        elif state == PULL_FAILED:
            self._pull_attempted = False

    # Cleared for the rest of a scan once embeddings turn out to be unavailable
    _embeddings_up = True

    def _embed_document(self, text):
        """Vector for one chunk while indexing, or None.

        After a failure a short test text tells a chunk the model can't handle
        from a model that isn't there. In the second case the rest of the scan
        doesn't ask again; ``_add_missing_vectors`` fills the gaps later.
        """
        if not self._embeddings_up:
            return None
        vec = self._embed(f"search_document: {text}")
        if vec is None and self._embed("search_document: test") is None:
            self._embeddings_up = False
        return vec

    # ------------------------------------------------------------------
    # Index loop
    # ------------------------------------------------------------------

    def _index_loop(self):
        time.sleep(20)  # let the session settle before the first scan
        while True:
            self._running.wait()  # paused by game mode: sleep until Resume
            try:
                self._scan_once()
            except Exception as exc:  # never kill the loop
                log.error("scan error: %s", exc, exc_info=True)
            self._rescan_event.wait(RESCAN_INTERVAL)
            self._rescan_event.clear()

    def _start_watchdog(self):
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            class IndexHandler(FileSystemEventHandler):
                def __init__(self, service):
                    self.service = service
                    self.debounce_timer = None
                    self._timer_lock = threading.Lock()

                def on_any_event(self, event):
                    if event.is_directory:
                        return

                    paths_to_check = []
                    if hasattr(event, "dest_path"):
                        paths_to_check.append(event.dest_path)
                    if event.src_path:
                        paths_to_check.append(event.src_path)

                    should_trigger = False
                    for p in paths_to_check:
                        p_path = Path(p)
                        if p_path.suffix.lower() in indexer.INDEX_EXTENSIONS:
                            if not indexer.in_excluded_dir(p_path):
                                should_trigger = True
                                break

                    if should_trigger:
                        self.trigger_rescan()

                def trigger_rescan(self):
                    with self._timer_lock:
                        if self.debounce_timer:
                            self.debounce_timer.cancel()
                        self.debounce_timer = threading.Timer(2.0, self._set_event)
                        self.debounce_timer.start()

                def _set_event(self):
                    self.service._rescan_event.set()

            self.observer = Observer()
            handler = IndexHandler(self)

            watch_count = 0
            for rel in index_roots():
                path = Path.home() / rel
                if path.is_dir():
                    self.observer.schedule(handler, str(path), recursive=True)
                    watch_count += 1

            if watch_count > 0:
                self.observer.start()
                log.info("Started watchdog observer on %d directories.", watch_count)
            else:
                log.warning("No directories found to watch with watchdog.")
        except Exception as e:
            log.warning("Failed to initialize watchdog: %s. Falling back to polling watcher.", e)
            threading.Thread(target=self._watch_loop, daemon=True).start()

    def _watch_loop(self):
        """Lightweight polling watcher for environments without inotify.

        Scans candidate files and triggers a rescan when mtimes change. Uses a
        low-overhead polling interval so it is safe to run on low-end devices.
        Periodically rebuilds the known dict to prevent unbounded growth.
        """
        known: dict[str, float | None] = {}
        cycle = 0
        while True:
            try:
                changed = False
                # Rebuild known dict every 100 cycles (~17 minutes) to prune
                # disappeared files and cap memory usage.
                if cycle % 100 == 0 and known:
                    known.clear()
                cycle += 1
                for path in indexer.iter_candidate_files(Path.home(), index_roots()):
                    try:
                        mtime = Path(path).stat().st_mtime
                    except OSError:
                        mtime = None
                    prev = known.get(path)
                    if prev is None:
                        known[path] = mtime
                        changed = True
                    else:
                        if mtime is None:
                            # disappeared
                            known.pop(path, None)
                            changed = True
                        elif abs(mtime - prev) > 0.5:
                            known[path] = mtime
                            changed = True
                if changed:
                    self._rescan_event.set()
            except Exception:
                pass
            time.sleep(10)

    def _scan_once(self):
        db = open_db()
        with self._lock:
            self._stats["indexing"] = True
        files = 0
        self._embeddings_up = True
        try:
            known_mtimes = {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT path, mtime FROM chunks GROUP BY path"
                    " UNION ALL SELECT path, mtime FROM textless"
                ).fetchall()
            }
            for path in indexer.iter_candidate_files(Path.home(), index_roots()):
                if not self._running.is_set():
                    # Paused mid-scan: keep what is indexed so far and stop. The
                    # scan starts over (cheaply, by mtime) after Resume.
                    db.commit()
                    return
                try:
                    mtime = Path(path).stat().st_mtime
                except OSError:
                    continue

                known_mtime = known_mtimes.get(path)
                if known_mtime is not None and abs(known_mtime - mtime) < 0.5:
                    files += 1
                    continue

                pages = indexer.read_pages(path)
                if pages is None:
                    continue
                self._reindex_file(db, path, mtime, pages)
                files += 1
            # Drop rows for files that no longer exist or are no longer wanted.
            downloads = None if "Downloads" in index_roots() else Path.home() / "Downloads"
            for (path,) in db.execute(
                "SELECT path FROM chunks UNION SELECT path FROM textless"
            ).fetchall():
                if not Path(path).exists() or (downloads and Path(path).is_relative_to(downloads)):
                    self._delete_file(db, path)
            db.commit()
            self._add_missing_vectors(db)
            total_chunks = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            with self._lock:
                self._stats.update(
                    files=files,
                    chunks=total_chunks,
                    vector_backend=vec_table_ready(db),
                    last_scan=time.time(),
                )
        finally:
            with self._lock:
                self._stats["indexing"] = False
            db.close()

    def _delete_file(self, db, path):
        ids = [r[0] for r in db.execute("SELECT id FROM chunks WHERE path=?", (path,)).fetchall()]
        for cid in ids:
            db.execute(
                "INSERT INTO fts_chunks(fts_chunks, rowid, text)"
                " VALUES ('delete', ?,"
                " (SELECT text FROM chunks WHERE id=?))",
                (cid, cid),
            )
            try:
                db.execute("DELETE FROM vec_chunks WHERE rowid=?", (cid,))
            except sqlite3.OperationalError:
                pass
        db.execute("DELETE FROM chunks WHERE path=?", (path,))
        db.execute("DELETE FROM textless WHERE path=?", (path,))

    def _reindex_file(self, db, path, mtime, pages):
        """Index a file from its ``(page, text)`` list. A chunk never spans two pages."""
        self._delete_file(db, path)
        chunks = [(page, chunk) for page, text in pages for chunk in indexer.chunk_text(text)]
        if not chunks:
            db.execute("INSERT INTO textless(path, mtime) VALUES (?,?)", (path, mtime))
        for idx, (page, chunk) in enumerate(chunks):
            cur = db.execute(
                "INSERT INTO chunks(path, mtime, chunk_idx, text, page) VALUES (?,?,?,?,?)",
                (path, mtime, idx, chunk, page),
            )
            cid = cur.lastrowid
            db.execute("INSERT INTO fts_chunks(rowid, text) VALUES (?,?)", (cid, chunk))
            vec = self._embed_document(chunk)
            if vec:
                self._store_vector(db, cid, vec)
        db.commit()

    @staticmethod
    def _store_vector(db, chunk_id, vec):
        """Save one vector. False if the vector table is missing or has another size."""
        if not vec_table_ready(db, dim=len(vec)):
            return False
        try:
            db.execute(
                "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
                (chunk_id, json.dumps(vec)),
            )
        except sqlite3.OperationalError as exc:
            log.debug("Could not store a vector: %s", exc)
            return False
        return True

    _BACKFILL_BATCH = 32

    def _add_missing_vectors(self, db):
        """Embed chunks that were indexed while no embedding model was available.

        Without this they would stay keyword-only: their files don't change, so
        no later scan touches them. Returns how many vectors were added.
        """
        if not HAVE_SQLITE_VEC:
            return 0
        ids = {r[0] for r in db.execute("SELECT id FROM chunks")}
        if vec_table_ready(db):
            try:
                ids -= {r[0] for r in db.execute("SELECT rowid FROM vec_chunks")}
            except sqlite3.OperationalError:
                return 0
        added = 0
        for n, chunk_id in enumerate(sorted(ids), start=1):
            if not self._running.is_set() or not self._embeddings_up:
                break
            row = db.execute("SELECT text FROM chunks WHERE id=?", (chunk_id,)).fetchone()
            vec = self._embed_document(row[0])
            if vec:
                if not self._store_vector(db, chunk_id, vec):
                    break  # every other vector would be refused too
                added += 1
            if n % self._BACKFILL_BATCH == 0:
                db.commit()
        db.commit()
        if added:
            log.info("Added %d missing vectors", added)
        return added

    # ------------------------------------------------------------------
    # D-Bus API
    # ------------------------------------------------------------------

    @rate_limited(rate=30, window_seconds=60)
    @dbus.service.method(
        "org.axonos.Search",
        in_signature="si",
        out_signature="s",
        async_callbacks=("ok", "err"),
    )
    def Query(self, query, limit, ok=None, err=None):
        """Hybrid search: vector and FTS5 keyword results fused with RRF.

        Falls back to keyword-only when embeddings are unavailable.
        Returns a JSON array of {path, snippet, score, backend}.
        """
        return self.run_in_worker(lambda: self._query(query, limit), ok, err)

    def _query(self, query, limit):
        limit = max(1, min(int(limit) or 8, 25))
        db = open_db()
        try:
            vector = self._vector_query(db, str(query), limit * 2)
            keyword = self._keyword_query(db, str(query), limit * 2)
            if not vector:
                return json.dumps(keyword[:limit])
            return json.dumps(self._fuse_files(vector, keyword, limit))
        finally:
            db.close()

    @staticmethod
    def _fuse_files(vector, keyword, limit):
        """Merge two per-file result lists with Reciprocal Rank Fusion."""
        by_path = {}
        for r in keyword + vector:  # vector snippets win when both exist
            by_path[r["path"]] = r
        fused = rag.rrf_merge([[r["path"] for r in vector], [r["path"] for r in keyword]])
        both = {r["path"] for r in vector} & {r["path"] for r in keyword}
        out = []
        for path, score in fused[:limit]:
            out.append(
                {
                    **by_path[path],
                    "score": round(score, 5),
                    "backend": "hybrid" if path in both else by_path[path]["backend"],
                }
            )
        return out

    _KIND_POOL = 400

    def _retrieve_chunks(self, db, question, limit, kind=""):
        """Best chunks for *question*: RRF over vector and keyword chunk ranks.

        *kind* is one of ``indexer.KINDS``, or empty for every file.
        """
        wanted = "SELECT 1 FROM chunks c WHERE c.id = {} AND kind_of(c.path) = ?"
        lists = []
        vec = self._embed(f"search_query: {question}") if vec_table_ready(db) else None
        if vec:
            try:
                rows = db.execute(
                    "SELECT v.rowid FROM vec_chunks v WHERE v.embedding MATCH ? AND v.k = ?"
                    " ORDER BY v.distance",
                    (json.dumps(vec), self._KIND_POOL if kind else limit * 3),
                ).fetchall()
                near = [r[0] for r in rows]
                if kind:
                    near = [i for i in near if db.execute(wanted.format("?"), (i, kind)).fetchone()]
                lists.append(near[: limit * 3])
            except sqlite3.OperationalError:
                pass
        terms = self._fts_terms(question)
        if terms:
            try:
                only = f" AND EXISTS ({wanted.format('fts_chunks.rowid')})" if kind else ""
                rows = db.execute(
                    f"SELECT rowid FROM fts_chunks WHERE fts_chunks MATCH ?{only}"  # nosec B608
                    " ORDER BY rank LIMIT ?",
                    (terms, *([kind] if kind else []), limit * 3),
                ).fetchall()
                lists.append([r[0] for r in rows])
            except sqlite3.OperationalError:
                pass
        ids = [cid for cid, _ in rag.rrf_merge(lists, limit=limit)]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = db.execute(
            f"SELECT id, path, text, page FROM chunks WHERE id IN ({marks})",  # nosec B608
            ids,
        ).fetchall()
        found = {
            r[0]: {"path": r[1], "text": r[2], **({"page": r[3]} if r[3] else {})} for r in rows
        }
        return [found[i] for i in ids if i in found]

    @dbus.service.method(
        "org.axonos.Search",
        in_signature="si",
        out_signature="s",
        async_callbacks=("ok", "err"),
    )
    @rate_limited(rate=60, window_seconds=60)
    def Retrieve(self, question, limit, ok=None, err=None):
        """Passages (not files) most relevant to *question*.

        Returns a JSON array of {path, text}, with the page if the file has pages.
        """
        return self.run_in_worker(lambda: self._retrieve(question, limit), ok, err)

    def _retrieve(self, question, limit, kind=""):
        limit = max(1, min(int(limit) or 6, 12))
        db = open_db()
        try:
            chunks = self._retrieve_chunks(db, str(question)[:1000], limit, kind)
        finally:
            db.close()
        return json.dumps(rag.select_context(chunks))

    @dbus.service.method(
        "org.axonos.Search",
        in_signature="si",
        out_signature="s",
        async_callbacks=("ok", "err"),
    )
    @rate_limited(rate=20, window_seconds=60)
    def Ask(self, question, limit, ok=None, err=None):
        """Answer a question from the user's files, with citations.

        Only a model on this computer sees the files. Returns JSON {answer,
        citations: [{id, path, snippet, page?, url?}]} or {error, citations}.
        """
        return self.run_in_worker(lambda: self._ask(question, limit), ok, err)

    @dbus.service.method(
        "org.axonos.Search",
        in_signature="sis",
        out_signature="s",
        async_callbacks=("ok", "err"),
    )
    @rate_limited(rate=20, window_seconds=60)
    def AskIn(self, question, limit, kind, ok=None, err=None):
        """Like ``Ask``, from one kind of file: documents, web, notes or code."""
        return self.run_in_worker(lambda: self._ask(question, limit, str(kind)), ok, err)

    @dbus.service.method(
        "org.axonos.Search",
        in_signature="s",
        out_signature="s",
        async_callbacks=("ok", "err"),
    )
    @rate_limited(rate=20, window_seconds=60)
    def SaveWebPage(self, address, ok=None, err=None):
        """Save the text of a web page, or a PDF, to Documents/Research/Web.

        Returns JSON {path} or {error}.
        """
        return self.run_in_worker(lambda: self._save(research.save_web_page, str(address)), ok, err)

    @dbus.service.method("org.axonos.Search", in_signature="ss", out_signature="s")
    @rate_limited(rate=30, window_seconds=60)
    def SaveNote(self, title, text):
        """Save a note to Documents/Research/Notes. Returns JSON {path} or {error}."""
        return self._save(research.save_note, str(title), str(text))

    def _save(self, action, *args):
        try:
            path = action(*args, Path.home())
        except research.ResearchError as error:
            return json.dumps({"error": str(error)})
        except OSError as error:
            log.warning("Could not save: %s", error)
            return json.dumps({"error": _("The file could not be saved.")})
        self._rescan_event.set()
        return json.dumps({"path": str(path)})

    def _ask(self, question, limit, kind=""):
        question = str(question).strip()[:1000]
        if not question:
            return json.dumps({"error": "empty question"})
        if kind and kind not in indexer.KINDS:
            return json.dumps({"error": f"unknown kind of file: {kind}"})
        chunks = json.loads(self._retrieve(question, limit, kind))
        if not chunks:
            return json.dumps(
                {"answer": "I couldn't find anything about that in your files.", "citations": []}
            )
        sources = rag.citations(chunks)
        for source in sources:
            if url := research.web_source(source["path"]):
                source["url"] = url
        brain = self._brain()
        if brain is None:
            return json.dumps({"error": "AI is not running", "citations": sources})
        try:
            answer = str(
                brain.GenerateLocal(rag.build_answer_prompt(question, chunks), timeout=120)
            )
        except dbus.exceptions.DBusException as e:
            return json.dumps({"error": str(e), "citations": sources})
        # Brain reports its own problems inside the reply text
        error = split_error(answer)[1]
        if error is None and answer.startswith('{"error"'):
            error = str(json.loads(answer)["error"])
        if error is not None:
            return json.dumps({"error": error, "citations": sources})
        return json.dumps({"answer": answer, "citations": sources})

    def _vector_query(self, db, query, limit):
        if not vec_table_ready(db):
            return None
        vec = self._embed(f"search_query: {query}")
        if not vec:
            return None
        try:
            rows = db.execute(
                "SELECT c.path, c.text, v.distance"
                " FROM vec_chunks v JOIN chunks c ON c.id = v.rowid"
                " WHERE v.embedding MATCH ? AND v.k = ?"
                " ORDER BY v.distance",
                (json.dumps(vec), limit * 3),
            ).fetchall()
        except sqlite3.OperationalError:
            return None
        out, seen = [], set()
        for path, text, dist in rows:
            if path in seen:
                continue
            # Filter out low-relevance vector matches
            if float(dist) >= 4.0:
                continue
            seen.add(path)
            out.append(
                {
                    "path": path,
                    "snippet": text[:220],
                    "score": round(1.0 / (1.0 + float(dist)), 4),
                    "backend": "vector",
                }
            )
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _escape_fts5_token(token):
        """Escape FTS5 special characters in a search token.

        Defense-in-depth: double quotes are also stripped here in addition to
        the pre-processing ``query.replace('"', ' ')`` in ``_keyword_query``.
        This prevents FTS5 query injection via crafted input if the outer
        replacement is ever bypassed or refactored.
        """
        # Strip characters that are meaningful to the FTS5 query parser
        for ch in ('"', "*", "-", "(", ")", ":", "^", "~", "\\"):
            token = token.replace(ch, "")
        # Remove bare "OR" which is an FTS5 keyword
        if token.upper() == "OR":
            return ""
        return token

    def _fts_terms(self, query):
        """Safe FTS5 OR-query for *query*; empty when nothing searchable is left."""
        raw_tokens = [t for t in query.replace('"', " ").split() if t]
        safe_tokens = [self._escape_fts5_token(t) for t in raw_tokens]
        safe_tokens = [t for t in safe_tokens if t]
        return " OR ".join(f'"{t}"' for t in safe_tokens)

    def _keyword_query(self, db, query, limit):
        terms = self._fts_terms(query)
        if not terms:
            return []
        try:
            rows = db.execute(
                "SELECT c.path, snippet(fts_chunks, 0, '', '', '…', 24), rank"
                " FROM fts_chunks JOIN chunks c ON c.id = fts_chunks.rowid"
                " WHERE fts_chunks MATCH ? ORDER BY rank LIMIT ?",
                (terms, limit * 3),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        out, seen = [], set()
        for path, snip, rank in rows:
            if path in seen:
                continue
            seen.add(path)
            out.append(
                {
                    "path": path,
                    "snippet": snip[:220],
                    "score": round(-float(rank), 4),
                    "backend": "keyword",
                }
            )
            if len(out) >= limit:
                break
        return out

    @dbus.service.method("org.axonos.Search", in_signature="", out_signature="b")
    def Reindex(self):
        """Trigger a rescan now."""
        self._rescan_event.set()
        return True

    @dbus.service.method("org.axonos.Search", in_signature="", out_signature="b")
    def Pause(self):
        """Stop indexing (game mode). The scan in progress stops at the next file."""
        self._running.clear()
        with self._lock:
            self._stats["paused"] = True
        return True

    @dbus.service.method("org.axonos.Search", in_signature="", out_signature="b")
    def Resume(self):
        """Continue indexing."""
        with self._lock:
            was_paused = self._stats["paused"]
            self._stats["paused"] = False
        self._running.set()
        if was_paused:
            self._rescan_event.set()
        return True

    @dbus.service.method("org.axonos.Search", in_signature="", out_signature="s")
    def GetStats(self):
        with self._lock:
            return json.dumps(self._stats.copy())


if __name__ == "__main__":
    SearchService.main()
