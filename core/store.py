"""SQLite WAL-backed persistent storage for the Antigravity AGI Cognitive OS."""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS memories (
        id TEXT PRIMARY KEY,
        tier TEXT NOT NULL CHECK(tier IN ('episodic','semantic','procedural','working')),
        workspace TEXT NOT NULL DEFAULT 'global',
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        tags_json TEXT NOT NULL DEFAULT '[]',
        importance REAL NOT NULL DEFAULT 0.5,
        confidence REAL NOT NULL DEFAULT 0.8,
        access_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_accessed_at TEXT NOT NULL,
        superseded_by TEXT,
        source TEXT NOT NULL DEFAULT 'agent'
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
        memory_id UNINDEXED,
        title,
        content,
        tags,
        tokenize='porter unicode61'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_nodes (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL DEFAULT 'global',
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        canonical_key TEXT NOT NULL,
        attributes_json TEXT NOT NULL DEFAULT '{}',
        confidence REAL NOT NULL DEFAULT 0.8,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(workspace, kind, canonical_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kg_edges (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL DEFAULT 'global',
        src_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
        relation TEXT NOT NULL,
        dst_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
        weight REAL NOT NULL DEFAULT 1.0,
        evidence TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(workspace, src_id, relation, dst_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goals (
        id TEXT PRIMARY KEY,
        parent_id TEXT REFERENCES goals(id) ON DELETE SET NULL,
        workspace TEXT NOT NULL DEFAULT 'global',
        conversation_id TEXT,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
        verification_command TEXT,
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','active','blocked','verifying','done','failed')),
        priority INTEGER NOT NULL DEFAULT 5,
        confidence REAL NOT NULL DEFAULT 0.5,
        depends_on_json TEXT NOT NULL DEFAULT '[]',
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS hypotheses (
        id TEXT PRIMARY KEY,
        goal_id TEXT REFERENCES goals(id) ON DELETE SET NULL,
        workspace TEXT NOT NULL DEFAULT 'global',
        statement TEXT NOT NULL,
        predictions_json TEXT NOT NULL DEFAULT '[]',
        falsification_test TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','supported','refuted')),
        confidence REAL NOT NULL DEFAULT 0.5,
        evidence_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blackboard_entries (
        id TEXT PRIMARY KEY,
        topic TEXT NOT NULL,
        workspace TEXT NOT NULL DEFAULT 'global',
        author TEXT NOT NULL,
        entry_type TEXT NOT NULL CHECK(entry_type IN ('proposal','critique','evidence','decision','question')),
        content TEXT NOT NULL,
        parent_id TEXT REFERENCES blackboard_entries(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','superseded')),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evolved_skills (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('draft','staged','promoted','rolled_back','rejected')),
        description TEXT NOT NULL,
        content TEXT NOT NULL,
        validation_report_json TEXT NOT NULL DEFAULT '{}',
        target_path TEXT,
        source_episodes_json TEXT NOT NULL DEFAULT '[]',
        success_count INTEGER NOT NULL DEFAULT 0,
        failure_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        promoted_at TEXT,
        UNIQUE(name, version)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_memories_ws_tier ON memories(workspace, tier, superseded_by)",
    "CREATE INDEX IF NOT EXISTS idx_memories_updated ON memories(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_kg_nodes_ws_key ON kg_nodes(workspace, canonical_key)",
    "CREATE INDEX IF NOT EXISTS idx_kg_edges_ws_src ON kg_edges(workspace, src_id)",
    "CREATE INDEX IF NOT EXISTS idx_kg_edges_ws_dst ON kg_edges(workspace, dst_id)",
    "CREATE INDEX IF NOT EXISTS idx_kg_edges_rel ON kg_edges(relation)",
    "CREATE INDEX IF NOT EXISTS idx_goals_ws_status ON goals(workspace, status)",
    "CREATE INDEX IF NOT EXISTS idx_hypotheses_ws_goal ON hypotheses(workspace, goal_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_blackboard_ws_topic ON blackboard_entries(workspace, topic, status)",
    "CREATE INDEX IF NOT EXISTS idx_evolved_skills_name ON evolved_skills(name, status)",
)


def now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_id(prefix: str) -> str:
    """Generate a prefixed unique identifier."""
    clean = prefix.strip().rstrip("_") or "id"
    return f"{clean}_{uuid.uuid4().hex[:12]}"


def resolve_data_dir(explicit_dir: str | Path | None = None) -> Path:
    """Resolve and create the persistent plugin data directory."""
    candidate: str | Path | None = None
    if explicit_dir is not None and str(explicit_dir).strip():
        candidate = explicit_dir
    elif os.environ.get("PLUGIN_DATA", "").strip():
        candidate = os.environ["PLUGIN_DATA"].strip()
    elif os.environ.get("AGI_DATA_DIR", "").strip():
        candidate = os.environ["AGI_DATA_DIR"].strip()
    else:
        candidate = Path.home() / ".gemini" / "config" / "antigravity-agi" / "data"

    path = Path(candidate).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


class CognitiveStore:
    """Thread-safe and process-safe SQLite WAL storage layer."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        data_dir: str | Path | None = None,
    ) -> None:
        if db_path is not None and str(db_path).strip():
            resolved_db = Path(db_path).expanduser()
            resolved_data = (
                resolve_data_dir(data_dir)
                if data_dir is not None and str(data_dir).strip()
                else resolved_db.parent
            )
            resolved_data.mkdir(parents=True, exist_ok=True)
            resolved_db.parent.mkdir(parents=True, exist_ok=True)
            self.data_dir: Path = resolved_data
            self.db_path: Path = resolved_db
        else:
            self.data_dir = resolve_data_dir(data_dir)
            self.db_path = self.data_dir / "cognitive_os.db"

        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        """Open a configured SQLite connection with WAL mode and foreign keys."""
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        self._apply_pragmas(conn)
        return conn

    def _apply_pragmas(self, conn: sqlite3.Connection) -> None:
        """Apply connection PRAGMAs with brief retry if WAL switch contends."""
        for attempt in range(5):
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute("PRAGMA synchronous=NORMAL")
                return
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() and attempt < 4:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Execute a write-safe transaction, committing on success and rolling back on error."""
        conn = self.connect()
        conn.isolation_level = None
        try:
            for attempt in range(5):
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" in str(exc).lower() and attempt < 4:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    raise
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        """Create all required tables, FTS5 index, and secondary indexes."""
        with self.transaction() as conn:
            for stmt in SCHEMA_SQL:
                conn.execute(stmt)
