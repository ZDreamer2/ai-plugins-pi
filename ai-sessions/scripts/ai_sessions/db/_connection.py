"""SQLite connection management, ATTACH support, and safe upsert/FTS helpers."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from ._schema import ensure_retro_schema, ensure_sessions_schema

DEFAULT_DB_DIR = Path.home() / ".local" / "share" / "ai-sessions"
SESSIONS_DB_NAME = "sessions.db"
RETRO_DB_NAME = "retrospectives.db"


def resolve_db_dir(db_dir: str | Path | None = None) -> Path:
    """Resolve the database directory from explicit argument, env var, or default."""
    if db_dir is not None:
        return Path(db_dir).expanduser().resolve()
    env_dir = os.environ.get("AI_SESSIONS_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return DEFAULT_DB_DIR


def _apply_pragmas(conn: sqlite3.Connection, readonly: bool = False) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if not readonly:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")


def open_sessions_db(
    db_dir: str | Path | None = None,
    *,
    attach_retro: bool = False,
    readonly: bool = False,
    rebuild: bool = False,
) -> sqlite3.Connection:
    """Open sessions.db, initializing schemas and optionally attaching retrospectives.db."""
    root = resolve_db_dir(db_dir)
    if not readonly:
        root.mkdir(parents=True, exist_ok=True)
    sessions_path = root / SESSIONS_DB_NAME
    retro_path = root / RETRO_DB_NAME

    if rebuild and not readonly:
        for suffix in ("", "-wal", "-shm"):
            target = Path(f"{sessions_path}{suffix}")
            if target.exists():
                target.unlink()

    if not readonly:
        if attach_retro or not retro_path.exists():
            retro_conn = sqlite3.connect(str(retro_path))
            try:
                _apply_pragmas(retro_conn, readonly=False)
                ensure_retro_schema(retro_conn)
            finally:
                retro_conn.close()

    if readonly:
        uri = f"file:{sessions_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        _apply_pragmas(conn, readonly=True)
    else:
        conn = sqlite3.connect(str(sessions_path))
        _apply_pragmas(conn, readonly=False)
        ensure_sessions_schema(conn)

    if attach_retro and retro_path.exists():
        escaped = str(retro_path).replace("'", "''")
        conn.execute(f"ATTACH DATABASE '{escaped}' AS retro")

    return conn


def open_retro_db(db_dir: str | Path | None = None, *, readonly: bool = False) -> sqlite3.Connection:
    """Open retrospectives.db directly."""
    root = resolve_db_dir(db_dir)
    if not readonly:
        root.mkdir(parents=True, exist_ok=True)
    retro_path = root / RETRO_DB_NAME
    if readonly:
        conn = sqlite3.connect(f"file:{retro_path}?mode=ro", uri=True)
        _apply_pragmas(conn, readonly=True)
    else:
        conn = sqlite3.connect(str(retro_path))
        _apply_pragmas(conn, readonly=False)
        ensure_retro_schema(conn)
    return conn


def make_session_uid(harness: str, native_id: str, namespace: str = "local") -> str:
    """Build stable session UID: {harness}:{namespace}:{native_id}."""
    return f"{harness}:{namespace}:{native_id}"


def make_event_uid(session_uid: str, native_id_or_seq: str | int) -> str:
    """Build stable event UID: {session_uid}#e:{native_id_or_seq}."""
    return f"{session_uid}#e:{native_id_or_seq}"


def make_tool_call_uid(event_uid: str, ordinal: int) -> str:
    """Build stable tool call UID: {event_uid}#tc:{ordinal}."""
    return f"{event_uid}#tc:{ordinal}"


def upsert_workspace(
    conn: sqlite3.Connection,
    root_path: str,
    project_key: str | None = None,
    label: str | None = None,
    machine: str = "local",
    metadata: dict[str, Any] | None = None,
) -> int:
    """Insert or update a workspace row and return its integer ID."""
    meta_json = json.dumps(metadata, ensure_ascii=False) if metadata else None
    conn.execute(
        """
        INSERT INTO workspaces(machine, root_path, project_key, label, metadata_json)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(machine, root_path) DO UPDATE SET
            project_key = COALESCE(excluded.project_key, workspaces.project_key),
            label = COALESCE(excluded.label, workspaces.label),
            metadata_json = COALESCE(excluded.metadata_json, workspaces.metadata_json)
        """,
        (machine, root_path, project_key, label, meta_json),
    )
    row = conn.execute(
        "SELECT id FROM workspaces WHERE machine = ? AND root_path = ?",
        (machine, root_path),
    ).fetchone()
    assert row is not None
    return int(row[0])


def upsert_session(
    conn: sqlite3.Connection,
    *,
    harness: str,
    native_id: str,
    namespace: str = "local",
    workspace_id: int | None = None,
    cwd: str | None = None,
    title: str | None = None,
    started_at: int | None = None,
    last_event_at: int | None = None,
    ended_at: int | None = None,
    native_status: str | None = None,
    is_stub: int = 0,
    source_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[int, str]:
    """Upsert a session without clobbering richer existing data with stub/null fields."""
    uid = make_session_uid(harness, native_id, namespace)
    meta_json = json.dumps(metadata, ensure_ascii=False) if metadata else None
    conn.execute(
        """
        INSERT INTO sessions(
            uid, harness, namespace, native_id, workspace_id, cwd, title,
            started_at, last_event_at, ended_at, native_status, is_stub,
            source_id, metadata_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(harness, namespace, native_id) DO UPDATE SET
            workspace_id = COALESCE(excluded.workspace_id, sessions.workspace_id),
            cwd = COALESCE(excluded.cwd, sessions.cwd),
            title = CASE
                WHEN excluded.title IS NOT NULL AND excluded.title != '' THEN excluded.title
                ELSE sessions.title
            END,
            started_at = CASE
                WHEN sessions.started_at IS NULL THEN excluded.started_at
                WHEN excluded.started_at IS NULL THEN sessions.started_at
                ELSE MIN(sessions.started_at, excluded.started_at)
            END,
            last_event_at = CASE
                WHEN sessions.last_event_at IS NULL THEN excluded.last_event_at
                WHEN excluded.last_event_at IS NULL THEN sessions.last_event_at
                ELSE MAX(sessions.last_event_at, excluded.last_event_at)
            END,
            ended_at = COALESCE(excluded.ended_at, sessions.ended_at),
            native_status = COALESCE(excluded.native_status, sessions.native_status),
            is_stub = MIN(sessions.is_stub, excluded.is_stub),
            source_id = COALESCE(excluded.source_id, sessions.source_id),
            metadata_json = COALESCE(excluded.metadata_json, sessions.metadata_json)
        """,
        (
            uid,
            harness,
            namespace,
            native_id,
            workspace_id,
            cwd,
            title,
            started_at,
            last_event_at,
            ended_at,
            native_status,
            is_stub,
            source_id,
            meta_json,
        ),
    )
    row = conn.execute(
        "SELECT id, uid FROM sessions WHERE harness = ? AND namespace = ? AND native_id = ?",
        (harness, namespace, native_id),
    ).fetchone()
    assert row is not None
    return int(row[0]), str(row[1])


def upsert_message_fts(
    conn: sqlite3.Connection,
    message_id: int,
    *,
    user_body: str = "",
    agent_body: str = "",
) -> None:
    """Insert or replace one message_fts row keyed by messages.id."""
    conn.execute("DELETE FROM message_fts WHERE rowid = ?", (message_id,))
    if user_body or agent_body:
        conn.execute(
            "INSERT INTO message_fts(rowid, user_body, agent_body) VALUES (?, ?, ?)",
            (message_id, user_body, agent_body),
        )


def upsert_command_fts(conn: sqlite3.Connection, shell_command_id: int, command: str) -> None:
    """Insert or replace one command_fts row keyed by shell_commands.id."""
    conn.execute("DELETE FROM command_fts WHERE rowid = ?", (shell_command_id,))
    if command:
        conn.execute(
            "INSERT INTO command_fts(rowid, command) VALUES (?, ?)",
            (shell_command_id, command),
        )


def upsert_error_fts(conn: sqlite3.Connection, tool_result_id: int, error_text: str) -> None:
    """Insert or replace one error_fts row keyed by tool_results.id."""
    conn.execute("DELETE FROM error_fts WHERE rowid = ?", (tool_result_id,))
    if error_text:
        conn.execute(
            "INSERT INTO error_fts(rowid, error_text) VALUES (?, ?)",
            (tool_result_id, error_text),
        )


def delete_session_fts(conn: sqlite3.Connection, session_id: int) -> None:
    """Remove all FTS entries belonging to a session before full session re-ingest."""
    conn.execute(
        "DELETE FROM message_fts WHERE rowid IN (SELECT id FROM messages WHERE session_id = ?)",
        (session_id,),
    )
    conn.execute(
        "DELETE FROM command_fts WHERE rowid IN (SELECT id FROM shell_commands WHERE session_id = ?)",
        (session_id,),
    )
    conn.execute(
        "DELETE FROM error_fts WHERE rowid IN (SELECT id FROM tool_results WHERE session_id = ?)",
        (session_id,),
    )


def rebuild_fts(conn: sqlite3.Connection) -> None:
    """Rebuild all FTS5 indexes cleanly from canonical tables."""
    conn.execute("DELETE FROM message_fts")
    conn.execute(
        """
        INSERT INTO message_fts(rowid, user_body, agent_body)
        SELECT
            m.id,
            CASE WHEN m.role = 'user' THEN COALESCE(pt.clean_text, m.body, '') ELSE '' END,
            CASE WHEN m.role = 'assistant' THEN COALESCE(m.body, '') ELSE '' END
        FROM messages m
        LEFT JOIN prompt_texts pt ON pt.message_id = m.id
        WHERE m.role IN ('user', 'assistant')
          AND (
              (m.role = 'user' AND COALESCE(pt.clean_text, m.body, '') != '')
              OR (m.role = 'assistant' AND COALESCE(m.body, '') != '')
          )
        """
    )
    conn.execute("DELETE FROM command_fts")
    conn.execute(
        "INSERT INTO command_fts(rowid, command) SELECT id, command FROM shell_commands WHERE command != ''"
    )
    conn.execute("DELETE FROM error_fts")
    conn.execute(
        "INSERT INTO error_fts(rowid, error_text) "
        "SELECT id, error_text FROM tool_results WHERE error_text IS NOT NULL AND error_text != ''"
    )
