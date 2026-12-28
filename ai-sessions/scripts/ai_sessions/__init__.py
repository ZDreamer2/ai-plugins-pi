"""Intent: Public API for the ai-sessions local multi-harness session analytics package.

Usage:
    from ai_sessions import open_sessions_db, open_retro_db, redact_text, normalize_prompt
"""

from __future__ import annotations

from ._normalize import (
    NORMALIZER_VERSION,
    ExtractedSkill,
    PromptNormalization,
    ShellCommandInfo,
    classify_tool,
    format_utc_iso,
    make_relative_path,
    normalize_prompt,
    normalize_workspace,
    now_ms,
    parse_shell_command,
    parse_since_spec,
    parse_slash_command,
    parse_timestamp_ms,
    sha256_hex,
    unwrap_agy_arg,
    uri_to_path,
)
from ._redact import REDACTED, redact_text
from .db import (
    DEFAULT_DB_DIR,
    RETRO_DB_NAME,
    SESSIONS_DB_NAME,
    make_event_uid,
    make_session_uid,
    make_tool_call_uid,
    open_retro_db,
    open_sessions_db,
    rebuild_fts,
    resolve_db_dir,
    upsert_session,
    upsert_workspace,
)

__all__ = [
    "DEFAULT_DB_DIR",
    "NORMALIZER_VERSION",
    "REDACTED",
    "RETRO_DB_NAME",
    "SESSIONS_DB_NAME",
    "ExtractedSkill",
    "PromptNormalization",
    "ShellCommandInfo",
    "classify_tool",
    "format_utc_iso",
    "make_event_uid",
    "make_relative_path",
    "make_session_uid",
    "make_tool_call_uid",
    "normalize_prompt",
    "normalize_workspace",
    "now_ms",
    "open_retro_db",
    "open_sessions_db",
    "parse_shell_command",
    "parse_since_spec",
    "parse_slash_command",
    "parse_timestamp_ms",
    "rebuild_fts",
    "redact_text",
    "resolve_db_dir",
    "sha256_hex",
    "unwrap_agy_arg",
    "upsert_session",
    "upsert_workspace",
    "uri_to_path",
]
