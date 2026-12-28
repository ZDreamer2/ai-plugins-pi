"""Intent: SQLite schema, connection lifecycle, and upsert/FTS helpers for ai-sessions.

Usage:
    from ai_sessions.db import open_sessions_db, open_retro_db, upsert_session

    conn = open_sessions_db(attach_retro=True)
    session_id, uid = upsert_session(conn, harness="agy", native_id="abc")
"""

from __future__ import annotations

from ._connection import (
    DEFAULT_DB_DIR,
    RETRO_DB_NAME,
    SESSIONS_DB_NAME,
    delete_session_fts,
    make_event_uid,
    make_session_uid,
    make_tool_call_uid,
    open_retro_db,
    open_sessions_db,
    rebuild_fts,
    resolve_db_dir,
    upsert_command_fts,
    upsert_error_fts,
    upsert_message_fts,
    upsert_session,
    upsert_workspace,
)
from ._schema import (
    RETRO_SCHEMA_VERSION,
    SESSIONS_SCHEMA_VERSION,
    ensure_retro_schema,
    ensure_sessions_schema,
)

__all__ = [
    "DEFAULT_DB_DIR",
    "RETRO_DB_NAME",
    "RETRO_SCHEMA_VERSION",
    "SESSIONS_DB_NAME",
    "SESSIONS_SCHEMA_VERSION",
    "delete_session_fts",
    "ensure_retro_schema",
    "ensure_sessions_schema",
    "make_event_uid",
    "make_session_uid",
    "make_tool_call_uid",
    "open_retro_db",
    "open_sessions_db",
    "rebuild_fts",
    "resolve_db_dir",
    "upsert_command_fts",
    "upsert_error_fts",
    "upsert_message_fts",
    "upsert_session",
    "upsert_workspace",
]
