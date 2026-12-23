import os
import sqlite3
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

_parent = str(Path(__file__).resolve().parent.parent)
if _parent not in sys.path:
    sys.path.insert(0, _parent)
from constants import CONVERSATIONS_DB


def snippet_around(text: str, query: str, width: int = 120) -> str:
    """One line of *text* around the first occurrence of *query*."""
    text = " ".join(text.split())
    at = max(text.lower().find(" ".join(query.lower().split())), 0)
    start = max(0, at - width // 3)
    end = start + width
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


class ConversationStore:
    def __init__(self, db_path=None):
        if db_path is None:
            db_path = str(CONVERSATIONS_DB)

        # Ensure directory exists with restricted permissions
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db_path = db_path
        self._lock = threading.RLock()
        self._local = threading.local()
        # Track every connection ever created so close_all() can reach
        # thread-local connections whose owning thread has already exited.
        self._all_connections: list[sqlite3.Connection] = []
        self._init_db()
        # Restrict DB file permissions to owner-only (privacy: conversation history)
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _get_connection(self):
        """Return a per-thread SQLite connection, reusing if still open."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.execute("SELECT 1")
                return conn
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        self._local.conn = conn
        with self._lock:
            self._all_connections.append(conn)
        return conn

    def close(self):
        """Close the per-thread connection explicitly."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None
            with self._lock:
                self._all_connections = [c for c in self._all_connections if c is not conn]

    def close_all(self):
        """Close every connection ever created, including those from dead threads.

        Safe to call multiple times and from any thread.
        """
        with self._lock:
            conns = list(self._all_connections)
            self._all_connections.clear()
        for conn in conns:
            try:
                conn.close()
            except Exception:
                pass
        # Also clear the calling thread's local ref if present
        self.close()

    def __del__(self) -> None:
        self.close_all()

    def _init_db(self):
        conn = self._get_connection()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                system_prompt TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
        """)

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id)"
        )
        # Added later: databases created before archiving existed get the column
        columns = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        if "archived" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        conn.commit()
        # Connection stays open via threading.local() for reuse.

    def create_conversation(self, system_prompt=None, title=None, conv_id=None):
        if not conv_id:
            conv_id = str(uuid.uuid4())
        if not title:
            title = f"New Chat ({datetime.now().strftime('%Y-%m-%d %H:%M')})"

        with self._lock:
            conn = self._get_connection()
            conn.execute(
                "INSERT INTO conversations (id, title, system_prompt) VALUES (?, ?, ?)",
                (conv_id, title, system_prompt),
            )
            conn.commit()
        return conv_id

    def add_message(self, conversation_id, role, content):
        with self._lock:
            conn = self._get_connection()
            cursor = conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,))
            if not cursor.fetchone():
                conn.execute(
                    "INSERT INTO conversations (id, title) VALUES (?, ?)",
                    (
                        conversation_id,
                        f"New Chat ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
                    ),
                )

            conn.execute(
                "INSERT INTO messages (conversation_id, role, content) VALUES (?, ?, ?)",
                (conversation_id, role, content),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (conversation_id,),
            )
            conn.commit()

    def get_messages(self, conversation_id):
        with self._lock:
            conn = self._get_connection()
            cursor = conn.execute(
                "SELECT role, content, timestamp FROM messages WHERE conversation_id = ? ORDER BY id ASC",
                (conversation_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_system_prompt(self, conversation_id):
        """Return the conversation's own system prompt, or None."""
        with self._lock:
            conn = self._get_connection()
            row = conn.execute(
                "SELECT system_prompt FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            return row[0] if row else None

    def list_conversations(self):
        with self._lock:
            conn = self._get_connection()
            cursor = conn.execute(
                "SELECT id, title, system_prompt, created_at, updated_at, archived "
                "FROM conversations ORDER BY updated_at DESC"
            )
            return [dict(row) for row in cursor.fetchall()]

    def delete_conversation(self, conversation_id):
        with self._lock:
            conn = self._get_connection()
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            conn.commit()

    def update_title(self, conversation_id, title):
        with self._lock:
            conn = self._get_connection()
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (title, conversation_id),
            )
            conn.commit()

    def set_archived(self, conversation_id, archived):
        """Archive (hide from the main list) or restore a conversation."""
        with self._lock:
            conn = self._get_connection()
            cursor = conn.execute(
                "UPDATE conversations SET archived = ? WHERE id = ?",
                (1 if archived else 0, conversation_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def search_conversations(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Conversations with a user or assistant message containing *query*.

        One result per conversation, for its newest matching message, newest first.
        """
        safe_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._lock:
            rows = (
                self._get_connection()
                .execute(
                    """
                    SELECT c.id, c.title, c.archived, m.role, m.content, m.timestamp
                    FROM messages m JOIN conversations c ON m.conversation_id = c.id
                    WHERE m.id IN (
                        SELECT MAX(id) FROM messages
                        WHERE content LIKE ? ESCAPE '\\' AND role IN ('user', 'assistant')
                        GROUP BY conversation_id
                    )
                    ORDER BY m.id DESC LIMIT ?
                    """,
                    (f"%{safe_query}%", limit),
                )
                .fetchall()
            )
        return [
            {
                "conversation_id": r["id"],
                "title": r["title"],
                "archived": bool(r["archived"]),
                "role": r["role"],
                "snippet": snippet_around(r["content"], query),
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    def search_messages(self, query):
        with self._lock:
            conn = self._get_connection()
            try:
                safe_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                cursor = conn.execute(
                    """
                    SELECT m.conversation_id, c.title as conversation_title, m.role, m.content, m.timestamp
                    FROM messages m
                    JOIN conversations c ON m.conversation_id = c.id
                    WHERE m.content LIKE ? ESCAPE '\\'
                    ORDER BY m.timestamp DESC
                """,
                    (f"%{safe_query}%",),
                )
                return [dict(row) for row in cursor.fetchall()]
            finally:
                # Connection is per-thread and managed by _get_connection();
                # intentionally not closing here.
                pass
