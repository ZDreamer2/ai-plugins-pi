"""Antigravity CLI harness adapter for ai-sessions."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from .._normalize import (
    NORMALIZER_VERSION,
    classify_tool,
    make_relative_path,
    normalize_prompt,
    normalize_workspace,
    now_ms,
    parse_shell_command,
    parse_slash_command,
    parse_timestamp_ms,
    sha256_hex,
    unwrap_agy_arg,
)
from .._redact import redact_text
from ..db import (
    delete_session_fts,
    make_event_uid,
    make_tool_call_uid,
    upsert_command_fts,
    upsert_error_fts,
    upsert_message_fts,
    upsert_session,
    upsert_workspace,
)
from . import SyncOptions, SyncStats

DEFAULT_AGY_ROOT = Path.home() / ".gemini" / "antigravity-cli"
_MAX_BODY_CHARS = 65_536
_MAX_ARGS_CHARS = 4_096
_MAX_SUMMARY_CHARS = 512
_MAX_ERROR_CHARS = 1_024
_MAX_CMD_CHARS = 2_048

_CREATED_AT_RE = re.compile(r"^Created At:\s*(.+)$", re.MULTILINE)
_COMPLETED_AT_RE = re.compile(r"^Completed At:\s*(.+)$", re.MULTILINE)
_CONV_ID_RE = re.compile(r'"conversationId"\s*:\s*"([0-9a-fA-F\-]+)"')
_HERDR_KV_RE = re.compile(r"^(agent|kind|terminal|session):\s*(.+?)\s*$", re.MULTILINE)
_BICO_SESSION_ID_RE = re.compile(r"^sessionId:\s*(\S+)\s*$", re.MULTILINE)
_FORGE_PROMPT_CMD_RE = re.compile(r"forge-agent-prompt(?:['\"])?\s+([A-Za-z0-9_\-]+)\s+(.+)$", re.DOTALL)
_SKILL_MD_RE = re.compile(r"/skills/([^/]+)/SKILL\.md$", re.IGNORECASE)

_HERDR_KIND_MAP: dict[str, str] = {
    "agv": "agy",
    "agy": "agy",
    "antigravity": "agy",
    "pi": "pi",
    "claude": "claude",
    "codex": "codex",
}


def _norm_herdr_kind(raw: str | None) -> str:
    if not raw:
        return "unknown"
    key = raw.strip().lower()
    for prefix, target in _HERDR_KIND_MAP.items():
        if key == prefix or key.startswith(prefix + "_") or key.startswith(prefix + "-"):
            return target
    return key


def _extract_json_object(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_duration_from_generic(content: str) -> int | None:
    m1 = _CREATED_AT_RE.search(content)
    m2 = _COMPLETED_AT_RE.search(content)
    if not (m1 and m2):
        return None
    t1, _ = parse_timestamp_ms(m1.group(1))
    t2, _ = parse_timestamp_ms(m2.group(1))
    if t1 is None or t2 is None or t2 < t1:
        return None
    return t2 - t1


def _strip_generic_header(content: str) -> str:
    lines = content.splitlines()
    idx = 0
    while idx < len(lines) and (
        lines[idx].startswith("Created At:")
        or lines[idx].startswith("Completed At:")
        or lines[idx].startswith("Duration:")
    ):
        idx += 1
    return "\n".join(lines[idx:]).strip()


def _load_summary_metadata(root: Path) -> dict[str, dict[str, Any]]:
    db_path = root / "conversation_summaries.db"
    if not db_path.exists():
        return {}
    result: dict[str, dict[str, Any]] = {}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT conversation_id, title, workspace_uris, status,
                   parent_conversation_id, spawner_conversation_id,
                   nesting_depth, non_top_level, coordinator, killed,
                   last_modified_time
            FROM conversation_summaries
            """
        ).fetchall()
        for r in rows:
            ws_uris: list[str] = []
            raw_ws = r["workspace_uris"]
            if raw_ws:
                try:
                    parsed = json.loads(raw_ws)
                    if isinstance(parsed, list):
                        ws_uris = [str(u) for u in parsed if u]
                except (json.JSONDecodeError, ValueError):
                    pass
            result[str(r["conversation_id"])] = {
                "title": r["title"] or None,
                "workspace_uris": ws_uris,
                "status": r["status"] or None,
                "parent_conversation_id": r["parent_conversation_id"] or None,
                "spawner_conversation_id": r["spawner_conversation_id"] or None,
                "nesting_depth": r["nesting_depth"],
                "non_top_level": bool(r["non_top_level"]),
                "coordinator": bool(r["coordinator"]),
                "killed": bool(r["killed"]),
                "last_modified_time": r["last_modified_time"],
            }
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return result


def _read_jsonl_incremental(
    path: Path,
    committed_offset: int,
    committed_line: int,
    checkpoint_hash: str | None,
    force_full: bool,
) -> tuple[bool, list[tuple[int, int, int, bytes]], int, int, str | None]:
    """Read complete JSONL lines incrementally; returns (reset, rows, new_offset, new_line, new_hash)."""
    size = path.stat().st_size
    reset = force_full or committed_offset > size
    if not reset and committed_offset > 0 and checkpoint_hash:
        with path.open("rb") as fh:
            check_start = max(0, committed_offset - 512)
            fh.seek(check_start)
            tail = fh.read(committed_offset - check_start)
            if sha256_hex(tail.decode("utf-8", errors="replace")) != checkpoint_hash:
                reset = True

    start_offset = 0 if reset else committed_offset
    line_no = 0 if reset else committed_line
    rows: list[tuple[int, int, int, bytes]] = []
    cur_offset = start_offset

    with path.open("rb") as fh:
        fh.seek(start_offset)
        while True:
            raw_line = fh.readline()
            if not raw_line:
                break
            if not raw_line.endswith(b"\n"):
                # Incomplete trailing line (active write); stop before it
                break
            line_no += 1
            rows.append((line_no, cur_offset, len(raw_line), raw_line))
            cur_offset += len(raw_line)

        new_hash = checkpoint_hash
        if cur_offset > 0 and (reset or rows):
            check_start = max(0, cur_offset - 512)
            fh.seek(check_start)
            tail = fh.read(cur_offset - check_start)
            new_hash = sha256_hex(tail.decode("utf-8", errors="replace"))

    return reset, rows, cur_offset, line_no, new_hash


def _upsert_source(
    conn: sqlite3.Connection,
    *,
    harness: str,
    kind: str,
    path: str,
    real_path: str | None,
    size_bytes: int | None,
    mtime_ns: int | None,
    committed_offset: int,
    committed_line: int,
    checkpoint_hash: str | None,
    adapter_version: str,
    status: str = "ok",
    error_text: str | None = None,
) -> int:
    conn.execute(
        """
        INSERT INTO sources(
            harness, kind, path, real_path, size_bytes, mtime_ns,
            committed_offset, committed_line, checkpoint_hash,
            adapter_version, status, error_text, last_synced_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            real_path = excluded.real_path,
            size_bytes = excluded.size_bytes,
            mtime_ns = excluded.mtime_ns,
            committed_offset = excluded.committed_offset,
            committed_line = excluded.committed_line,
            checkpoint_hash = excluded.checkpoint_hash,
            adapter_version = excluded.adapter_version,
            status = excluded.status,
            error_text = excluded.error_text,
            last_synced_at = excluded.last_synced_at
        """,
        (
            harness,
            kind,
            path,
            real_path,
            size_bytes,
            mtime_ns,
            committed_offset,
            committed_line,
            checkpoint_hash,
            adapter_version,
            status,
            error_text,
            now_ms(),
        ),
    )
    row = conn.execute("SELECT id FROM sources WHERE path = ?", (path,)).fetchone()
    assert row is not None
    return int(row[0])


def _insert_link_obs(
    conn: sqlite3.Connection,
    *,
    source_session_id: int,
    event_id: int | None,
    tool_call_id: int | None,
    channel: str,
    obs_kind: str,
    target_harness: str | None = None,
    target_native_id: str | None = None,
    target_path: str | None = None,
    alias: str | None = None,
    occurred_at: int | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    payload_json = json.dumps(payload, ensure_ascii=False) if payload else None
    conn.execute(
        """
        INSERT OR IGNORE INTO link_observations(
            source_session_id, event_id, tool_call_id, channel, obs_kind,
            target_harness, target_native_id, target_path, alias, occurred_at, payload_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_session_id,
            event_id,
            tool_call_id,
            channel,
            obs_kind,
            target_harness,
            target_native_id,
            target_path,
            alias,
            occurred_at,
            payload_json,
        ),
    )


class AgyAdapter:
    """Adapter ingesting Antigravity CLI transcripts, summary DB metadata, and history.jsonl."""

    harness = "agy"
    adapter_version = "1"

    def sync(self, conn: sqlite3.Connection, options: SyncOptions) -> SyncStats:
        stats = SyncStats(harness=self.harness)
        root = options.roots.get(self.harness, DEFAULT_AGY_ROOT)
        if not root.exists():
            return stats

        self._sync_history(conn, root, options, stats)
        summaries = _load_summary_metadata(root)

        brain_dir = root / "brain"
        if not brain_dir.exists():
            return stats

        transcript_paths: list[Path] = []
        for entry in sorted(brain_dir.iterdir()):
            tpath = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if tpath.is_file():
                transcript_paths.append(tpath)

        for tpath in transcript_paths:
            stats.files_scanned += 1
            try:
                st = tpath.stat()
            except OSError as exc:
                stats.files_broken += 1
                stats.warnings.append(f"stat failed {tpath}: {exc}")
                continue

            mtime_ms = st.st_mtime_ns // 1_000_000
            if options.since_ms is not None and mtime_ms < options.since_ms:
                stats.files_skipped += 1
                continue

            path_str = str(tpath)
            existing = conn.execute(
                "SELECT id, size_bytes, mtime_ns, committed_offset, committed_line, checkpoint_hash, adapter_version "
                "FROM sources WHERE path = ?",
                (path_str,),
            ).fetchone()

            if (
                existing is not None
                and not options.full_rebuild
                and existing["size_bytes"] == st.st_size
                and existing["mtime_ns"] == st.st_mtime_ns
                and existing["adapter_version"] == self.adapter_version
            ):
                stats.files_skipped += 1
                continue

            conv_id = tpath.parents[2].name
            summary = summaries.get(conv_id, {})
            try:
                self._sync_transcript(conn, tpath, conv_id, st, existing, summary, options, stats)
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                conn.rollback()
                stats.warnings.append(f"failed ingesting {tpath}: {exc}")
                _upsert_source(
                    conn,
                    harness=self.harness,
                    kind="jsonl",
                    path=path_str,
                    real_path=str(tpath.resolve()),
                    size_bytes=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    committed_offset=0,
                    committed_line=0,
                    checkpoint_hash=None,
                    adapter_version=self.adapter_version,
                    status="error",
                    error_text=str(exc)[:512],
                )
                conn.commit()

        return stats

    def _sync_history(
        self,
        conn: sqlite3.Connection,
        root: Path,
        options: SyncOptions,
        stats: SyncStats,
    ) -> None:
        hpath = root / "history.jsonl"
        if not hpath.is_file():
            return
        st = hpath.stat()
        path_str = str(hpath)
        existing = conn.execute(
            "SELECT id, size_bytes, mtime_ns, committed_offset, committed_line, checkpoint_hash, adapter_version "
            "FROM sources WHERE path = ?",
            (path_str,),
        ).fetchone()
        if (
            existing is not None
            and not options.full_rebuild
            and existing["size_bytes"] == st.st_size
            and existing["mtime_ns"] == st.st_mtime_ns
            and existing["adapter_version"] == self.adapter_version
        ):
            return

        reset, rows, new_offset, new_line, new_hash = _read_jsonl_incremental(
            hpath,
            int(existing["committed_offset"]) if existing else 0,
            int(existing["committed_line"]) if existing else 0,
            existing["checkpoint_hash"] if existing else None,
            options.full_rebuild or (existing is not None and existing["adapter_version"] != self.adapter_version),
        )
        source_id = _upsert_source(
            conn,
            harness=self.harness,
            kind="history",
            path=path_str,
            real_path=str(hpath.resolve()),
            size_bytes=st.st_size,
            mtime_ns=st.st_mtime_ns,
            committed_offset=new_offset,
            committed_line=new_line,
            checkpoint_hash=new_hash,
            adapter_version=self.adapter_version,
        )
        if reset:
            conn.execute("DELETE FROM human_history WHERE source_id = ?", (source_id,))

        for line_no, _off, _length, raw_line in rows:
            try:
                obj = json.loads(raw_line.decode("utf-8", errors="replace"))
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(obj, dict):
                continue
            display = obj.get("display")
            if not isinstance(display, str) or not display.strip():
                continue
            norm = normalize_prompt(display, harness=self.harness)
            ts_ms, _ = parse_timestamp_ms(obj.get("timestamp"))
            conn.execute(
                """
                INSERT INTO human_history(
                    harness, conversation_native_id, workspace, occurred_at,
                    normalized_hash, clean_text, entry_type, source_id, line_no
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, line_no) DO UPDATE SET
                    conversation_native_id = excluded.conversation_native_id,
                    occurred_at = excluded.occurred_at,
                    normalized_hash = excluded.normalized_hash,
                    clean_text = excluded.clean_text
                """,
                (
                    self.harness,
                    obj.get("conversationId"),
                    obj.get("workspace"),
                    ts_ms,
                    norm.normalized_hash,
                    norm.clean_text[:4096],
                    obj.get("type"),
                    source_id,
                    line_no,
                ),
            )
        conn.commit()

    def _sync_transcript(
        self,
        conn: sqlite3.Connection,
        tpath: Path,
        conv_id: str,
        st: os.stat_result,
        existing: sqlite3.Row | None,
        summary: dict[str, Any],
        options: SyncOptions,
        stats: SyncStats,
    ) -> None:
        path_str = str(tpath)
        reset, rows, new_offset, new_line, new_hash = _read_jsonl_incremental(
            tpath,
            int(existing["committed_offset"]) if existing else 0,
            int(existing["committed_line"]) if existing else 0,
            existing["checkpoint_hash"] if existing else None,
            options.full_rebuild or (existing is not None and existing["adapter_version"] != self.adapter_version),
        )
        source_id = _upsert_source(
            conn,
            harness=self.harness,
            kind="jsonl",
            path=path_str,
            real_path=str(tpath.resolve()),
            size_bytes=st.st_size,
            mtime_ns=st.st_mtime_ns,
            committed_offset=new_offset,
            committed_line=new_line,
            checkpoint_hash=new_hash,
            adapter_version=self.adapter_version,
        )

        ws_uris = summary.get("workspace_uris") or []
        ws_id: int | None = None
        cwd: str | None = None
        if ws_uris:
            root_path, proj_key, label = normalize_workspace(ws_uris[0])
            if root_path:
                cwd = root_path
                ws_id = upsert_workspace(conn, root_path, proj_key, label)

        session_meta: dict[str, Any] = {}
        for k in (
            "non_top_level",
            "nesting_depth",
            "coordinator",
            "killed",
            "parent_conversation_id",
            "spawner_conversation_id",
            "workspace_uris",
        ):
            if k in summary and summary[k] not in (None, "", []):
                session_meta[k] = summary[k]

        session_id, session_uid = upsert_session(
            conn,
            harness=self.harness,
            native_id=conv_id,
            workspace_id=ws_id,
            cwd=cwd,
            title=summary.get("title"),
            native_status=summary.get("status"),
            is_stub=0,
            source_id=source_id,
            metadata=session_meta or None,
        )
        stats.sessions_upserted += 1

        if reset:
            delete_session_fts(conn, session_id)
            conn.execute("DELETE FROM events WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM link_observations WHERE source_session_id = ?", (session_id,))

        # Summary-level parent/spawner observation
        parent_conv = summary.get("spawner_conversation_id") or summary.get("parent_conversation_id")
        if parent_conv and parent_conv != conv_id:
            parent_sid, _ = upsert_session(conn, harness=self.harness, native_id=str(parent_conv), is_stub=1)
            _insert_link_obs(
                conn,
                source_session_id=parent_sid,
                event_id=None,
                tool_call_id=None,
                channel="agy.native",
                obs_kind="summary_parent",
                target_harness=self.harness,
                target_native_id=conv_id,
                payload={
                    "parent_conversation_id": summary.get("parent_conversation_id"),
                    "spawner_conversation_id": summary.get("spawner_conversation_id"),
                    "nesting_depth": summary.get("nesting_depth"),
                    "coordinator": summary.get("coordinator"),
                },
            )

        # Resume state for incremental appends
        prev_row = conn.execute(
            "SELECT id, seq FROM events WHERE session_id = ? ORDER BY seq DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        prev_event_id: int | None = int(prev_row["id"]) if prev_row else None
        next_seq = (int(prev_row["seq"]) + 1) if prev_row else 0

        # Track unmatched tool calls from the most recent PLANNER_RESPONSE
        pending_calls: list[dict[str, Any]] = []
        if not reset and prev_event_id is not None:
            pending_rows = conn.execute(
                """
                SELECT tc.id, tc.tool_name, tc.tool_namespace, tc.canonical_name, tc.args_json
                FROM tool_calls tc
                LEFT JOIN tool_results tr ON tr.tool_call_id = tc.id
                WHERE tc.session_id = ? AND tr.id IS NULL
                ORDER BY tc.id ASC
                """,
                (session_id,),
            ).fetchall()
            for pr in pending_rows:
                try:
                    parsed_args = json.loads(pr["args_json"]) if pr["args_json"] else {}
                except (json.JSONDecodeError, ValueError):
                    parsed_args = {}
                pending_calls.append(
                    {
                        "id": int(pr["id"]),
                        "tool_name": pr["tool_name"],
                        "tool_namespace": pr["tool_namespace"],
                        "canonical_name": pr["canonical_name"],
                        "args": parsed_args if isinstance(parsed_args, dict) else {},
                    }
                )

        min_ts: int | None = None
        max_ts: int | None = None

        for line_no, byte_offset, byte_length, raw_line in rows:
            try:
                obj = json.loads(raw_line.decode("utf-8", errors="replace"))
            except (json.JSONDecodeError, ValueError):
                stats.warnings.append(f"malformed JSON at {tpath}:{line_no}")
                continue
            if not isinstance(obj, dict):
                continue

            step_index = obj.get("step_index")
            step_int = int(step_index) if isinstance(step_index, int) else None
            seq = next_seq
            next_seq += 1

            step_type = str(obj.get("type") or "")
            step_source = str(obj.get("source") or "")
            status = obj.get("status")
            occurred_at, tz_offset = parse_timestamp_ms(obj.get("created_at"))
            if occurred_at is not None:
                min_ts = occurred_at if min_ts is None else min(min_ts, occurred_at)
                max_ts = occurred_at if max_ts is None else max(max_ts, occurred_at)

            if step_type == "USER_INPUT":
                kind = "message"
            elif step_type == "PLANNER_RESPONSE":
                kind = "message"
            elif step_type == "GENERIC":
                kind = "tool_result"
            elif step_type == "SYSTEM_MESSAGE":
                kind = "system_notification"
            else:
                kind = "unknown"

            native_id = f"step:{step_int}:l{line_no}" if step_int is not None else f"line:{line_no}"
            event_uid = make_event_uid(session_uid, native_id)
            ev_meta: dict[str, Any] = {}
            if step_source:
                ev_meta["source"] = step_source
            if status:
                ev_meta["status"] = status
            if obj.get("truncated_fields"):
                ev_meta["truncated_fields"] = obj["truncated_fields"]

            content = obj.get("content") if isinstance(obj.get("content"), str) else None
            duration_ms = _extract_duration_from_generic(content) if (kind == "tool_result" and content) else None

            cur = conn.execute(
                """
                INSERT INTO events(
                    uid, session_id, seq, native_id, parent_event_id, kind, native_kind,
                    occurred_at, tz_offset_min, duration_ms, source_id, line_no, step_index,
                    byte_offset, byte_length, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, seq) DO UPDATE SET
                    occurred_at = excluded.occurred_at,
                    duration_ms = excluded.duration_ms,
                    metadata_json = excluded.metadata_json
                """,
                (
                    event_uid,
                    session_id,
                    seq,
                    native_id,
                    prev_event_id,
                    kind,
                    step_type or None,
                    occurred_at,
                    tz_offset,
                    duration_ms,
                    source_id,
                    line_no,
                    step_int,
                    byte_offset,
                    byte_length,
                    json.dumps(ev_meta, ensure_ascii=False) if ev_meta else None,
                ),
            )
            event_id = int(cur.lastrowid or 0)
            if event_id == 0:
                row_ev = conn.execute(
                    "SELECT id FROM events WHERE session_id = ? AND seq = ?",
                    (session_id, seq),
                ).fetchone()
                assert row_ev is not None
                event_id = int(row_ev[0])
            prev_event_id = event_id
            stats.events_inserted += 1

            if step_type == "USER_INPUT":
                raw_text = content or ""
                norm = normalize_prompt(raw_text, harness=self.harness)
                retained = norm.clean_text[:_MAX_BODY_CHARS]
                is_trunc = 1 if len(norm.clean_text) > _MAX_BODY_CHARS else 0
                msg_meta: dict[str, Any] = {"source": step_source}
                if norm.clean_text.startswith("STEERING: "):
                    msg_meta["steering"] = True
                mcur = conn.execute(
                    """
                    INSERT INTO messages(
                        event_id, session_id, ordinal, role, body, body_chars, body_hash,
                        is_truncated, metadata_json
                    )
                    VALUES (?, ?, 0, 'user', ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        session_id,
                        retained,
                        len(raw_text),
                        sha256_hex(raw_text),
                        is_trunc,
                        json.dumps(msg_meta, ensure_ascii=False),
                    ),
                )
                msg_id = int(mcur.lastrowid or 0)
                conn.execute(
                    """
                    INSERT INTO prompt_texts(
                        message_id, clean_text, normalized_text, normalized_hash,
                        template_text, template_hash, removed_chars, extraction_method, normalizer_version
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        msg_id,
                        norm.clean_text[:_MAX_BODY_CHARS],
                        norm.normalized_text[:_MAX_BODY_CHARS],
                        norm.normalized_hash,
                        norm.template_text[:_MAX_BODY_CHARS],
                        norm.template_hash,
                        norm.removed_chars,
                        norm.extraction_method,
                        NORMALIZER_VERSION,
                    ),
                )
                upsert_message_fts(conn, msg_id, user_body=retained)
                slash = parse_slash_command(norm.clean_text)
                if slash:
                    s_name, s_sub, s_raw, s_args = slash
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO skill_invocations(
                            event_id, session_id, message_id, tool_call_id,
                            kind, name, subcommand, raw_name, arguments, method
                        )
                        VALUES (?, ?, ?, NULL, 'slash_command', ?, ?, ?, ?, 'slash_prefix')
                        """,
                        (event_id, session_id, msg_id, s_name, s_sub, s_raw, s_args),
                    )
                # User input starts a new turn; clear any stale unmatched tool calls
                pending_calls.clear()

            elif step_type == "PLANNER_RESPONSE":
                thinking = obj.get("thinking") if isinstance(obj.get("thinking"), str) else None
                prose = content or ""
                retained_prose = prose[:_MAX_BODY_CHARS] if prose else None
                model_name = obj.get("model") if isinstance(obj.get("model"), str) else None
                mcur = conn.execute(
                    """
                    INSERT INTO messages(
                        event_id, session_id, ordinal, role, body, body_chars, body_hash,
                        is_truncated, thinking_present, thinking_chars, model, stop_reason
                    )
                    VALUES (?, ?, 0, 'assistant', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        session_id,
                        retained_prose,
                        len(prose),
                        sha256_hex(prose) if prose else None,
                        1 if len(prose) > _MAX_BODY_CHARS else 0,
                        1 if thinking else 0,
                        len(thinking) if thinking is not None else None,
                        model_name,
                        str(status) if status else None,
                    ),
                )
                msg_id = int(mcur.lastrowid or 0)
                if retained_prose:
                    upsert_message_fts(conn, msg_id, agent_body=retained_prose)

                in_tok = obj.get("input_tokens")
                out_tok = obj.get("output_tokens")
                cache_tok = obj.get("cache_read_tokens")
                if any(v is not None for v in (in_tok, out_tok, cache_tok, model_name)):
                    total_tok = None
                    if isinstance(in_tok, int) and isinstance(out_tok, int):
                        total_tok = in_tok + out_tok + (cache_tok if isinstance(cache_tok, int) else 0)
                    conn.execute(
                        """
                        INSERT INTO model_usage(
                            event_id, session_id, message_id, ordinal, provider, model,
                            input_tokens, output_tokens, cache_read_tokens, total_tokens,
                            usage_semantics
                        )
                        VALUES (?, ?, ?, 0, 'google', ?, ?, ?, ?, ?, 'agy_planner_v1')
                        """,
                        (
                            event_id,
                            session_id,
                            msg_id,
                            model_name,
                            in_tok if isinstance(in_tok, int) else None,
                            out_tok if isinstance(out_tok, int) else None,
                            cache_tok if isinstance(cache_tok, int) else None,
                            total_tok,
                        ),
                    )

                raw_tcs = obj.get("tool_calls") or []
                if raw_tcs:
                    pending_calls.clear()
                for ordinal, tc in enumerate(raw_tcs):
                    if not isinstance(tc, dict):
                        continue
                    tname = str(tc.get("name") or "unknown")
                    raw_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    args = {str(k): unwrap_agy_arg(v) for k, v in raw_args.items()}
                    ns, canon, cap = classify_tool(self.harness, tname, args)
                    args_str_raw = json.dumps(args, ensure_ascii=False)
                    args_redacted = redact_text(args_str_raw, max_chars=_MAX_ARGS_CHARS)
                    tc_uid = make_tool_call_uid(event_uid, ordinal)
                    tcur = conn.execute(
                        """
                        INSERT INTO tool_calls(
                            uid, event_id, message_id, session_id, ordinal,
                            tool_name, tool_namespace, canonical_name, capability,
                            started_at, args_json, args_hash, args_bytes
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tc_uid,
                            event_id,
                            msg_id,
                            session_id,
                            ordinal,
                            tname,
                            ns,
                            canon,
                            cap,
                            occurred_at,
                            args_redacted,
                            sha256_hex(args_str_raw),
                            len(args_str_raw.encode("utf-8", errors="replace")),
                        ),
                    )
                    tc_id = int(tcur.lastrowid or 0)
                    pending_calls.append(
                        {
                            "id": tc_id,
                            "tool_name": tname,
                            "tool_namespace": ns,
                            "canonical_name": canon,
                            "args": args,
                        }
                    )

                    # File accesses
                    if cap in ("file.read", "file.edit", "file.write"):
                        target_raw = args.get("Path") or args.get("AbsolutePath") or args.get("path")
                        if isinstance(target_raw, str) and target_raw.strip():
                            op = cap.split(".", 1)[1]
                            absp, relp = make_relative_path(target_raw, cwd)
                            s_line = args.get("StartLine")
                            e_line = args.get("EndLine")
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO file_accesses(
                                    tool_call_id, session_id, ordinal, operation,
                                    raw_path, absolute_path, workspace_id, relative_path,
                                    start_line, end_line, method
                                )
                                VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, 'tool_arg')
                                """,
                                (
                                    tc_id,
                                    session_id,
                                    op,
                                    target_raw,
                                    absp,
                                    ws_id,
                                    relp,
                                    int(s_line) if isinstance(s_line, int) else None,
                                    int(e_line) if isinstance(e_line, int) else None,
                                ),
                            )
                            if op == "read" and absp:
                                sm = _SKILL_MD_RE.search(absp)
                                if sm:
                                    conn.execute(
                                        """
                                        INSERT OR IGNORE INTO skill_invocations(
                                            event_id, session_id, message_id, tool_call_id,
                                            kind, name, source_path, method
                                        )
                                        VALUES (?, ?, ?, ?, 'skill_read', ?, ?, 'skill_md_read')
                                        """,
                                        (event_id, session_id, msg_id, tc_id, sm.group(1), absp),
                                    )

                    # Shell commands & Herdr prompt observations
                    if cap == "shell.execute":
                        cmd_raw = args.get("CommandLine") or args.get("command")
                        if isinstance(cmd_raw, str) and cmd_raw.strip():
                            cmd_clean = redact_text(cmd_raw, max_chars=_MAX_CMD_CHARS) or ""
                            sh = parse_shell_command(cmd_clean)
                            scur = conn.execute(
                                """
                                INSERT OR IGNORE INTO shell_commands(
                                    tool_call_id, session_id, command, cwd,
                                    executable, command_head, normalized_command, command_hash, background
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    tc_id,
                                    session_id,
                                    cmd_clean,
                                    cwd,
                                    sh.executable,
                                    sh.command_head,
                                    sh.normalized_command[:_MAX_CMD_CHARS],
                                    sh.command_hash,
                                    1 if args.get("IsDaemon") else 0,
                                ),
                            )
                            if scur.lastrowid:
                                upsert_command_fts(conn, int(scur.lastrowid), cmd_clean)
                            # Herdr forge-agent-prompt observation
                            pm = _FORGE_PROMPT_CMD_RE.search(cmd_raw)
                            if pm:
                                _insert_link_obs(
                                    conn,
                                    source_session_id=session_id,
                                    event_id=event_id,
                                    tool_call_id=tc_id,
                                    channel="herdr",
                                    obs_kind="prompt",
                                    alias=pm.group(1).strip(),
                                    occurred_at=occurred_at,
                                    payload={"raw_args": pm.group(2).strip()[:4096]},
                                )

                    # MCP pi_prompt observation (on call side)
                    if ns == "pi" and canon == "pi_prompt":
                        mcp_args = args.get("Arguments")
                        if isinstance(mcp_args, dict):
                            mcp_sid = mcp_args.get("session_id")
                            mcp_msg = mcp_args.get("message")
                            if mcp_sid:
                                _insert_link_obs(
                                    conn,
                                    source_session_id=session_id,
                                    event_id=event_id,
                                    tool_call_id=tc_id,
                                    channel="mcp.pi",
                                    obs_kind="mcp_prompt",
                                    alias=str(mcp_sid),
                                    occurred_at=occurred_at,
                                    payload={"message": str(mcp_msg)[:4096] if mcp_msg else None},
                                )

            elif step_type == "GENERIC":
                matched = pending_calls.pop(0) if pending_calls else None
                tc_id_ref = matched["id"] if matched else None
                tc_name_ref = matched["tool_name"] if matched else None
                match_method = "agy_positional" if matched else "unmatched"
                match_conf = 0.9 if matched else None

                raw_content = content or ""
                body_only = _strip_generic_header(raw_content)
                exit_code = obj.get("exit_code")
                exit_int = int(exit_code) if isinstance(exit_code, int) else None
                is_err: int | None
                if status == "ERROR":
                    is_err = 1
                elif status == "DONE":
                    is_err = 0
                else:
                    is_err = None

                summary_txt = redact_text(body_only, max_chars=_MAX_SUMMARY_CHARS) if body_only else None
                err_txt: str | None = None
                if is_err == 1 or (exit_int is not None and exit_int != 0):
                    err_txt = redact_text(body_only or raw_content, max_chars=_MAX_ERROR_CHARS)

                tr_cur = conn.execute(
                    """
                    INSERT INTO tool_results(
                        event_id, session_id, ordinal, tool_call_id, tool_name,
                        native_status, is_error, exit_code, duration_ms, output_bytes,
                        summary, error_text, match_method, match_confidence
                    )
                    VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        session_id,
                        tc_id_ref,
                        tc_name_ref,
                        str(status) if status else None,
                        is_err,
                        exit_int,
                        duration_ms,
                        len(raw_content.encode("utf-8", errors="replace")),
                        summary_txt,
                        err_txt,
                        match_method,
                        match_conf,
                    ),
                )
                tr_id = int(tr_cur.lastrowid or 0)
                if err_txt and tr_id:
                    upsert_error_fts(conn, tr_id, err_txt)

                # Result-side link observations
                if matched:
                    self._record_result_link_obs(
                        conn,
                        session_id=session_id,
                        event_id=event_id,
                        matched=matched,
                        body=body_only,
                        occurred_at=occurred_at,
                    )

        # Update session started_at / last_event_at
        if min_ts is not None or max_ts is not None:
            upsert_session(
                conn,
                harness=self.harness,
                native_id=conv_id,
                started_at=min_ts,
                last_event_at=max_ts,
                is_stub=0,
            )

        stats.files_synced += 1

    def _record_result_link_obs(
        self,
        conn: sqlite3.Connection,
        *,
        session_id: int,
        event_id: int,
        matched: dict[str, Any],
        body: str,
        occurred_at: int | None,
    ) -> None:
        tc_id = int(matched["id"])
        tname = matched["tool_name"]
        ns = matched["tool_namespace"]
        canon = matched["canonical_name"]
        args = matched["args"]

        if tname == "invoke_subagent":
            m = _CONV_ID_RE.search(body)
            if m:
                _insert_link_obs(
                    conn,
                    source_session_id=session_id,
                    event_id=event_id,
                    tool_call_id=tc_id,
                    channel="agy.native",
                    obs_kind="spawn_receipt",
                    target_harness="agy",
                    target_native_id=m.group(1),
                    occurred_at=occurred_at,
                    payload={"role": args.get("Role"), "type_name": args.get("TypeName")},
                )
            return

        if ns == "pi" and canon in ("pi_spawn", "pi_close", "pi_status"):
            parsed = _extract_json_object(body)
            mcp_args = args.get("Arguments") if isinstance(args.get("Arguments"), dict) else {}
            short_id = (parsed or {}).get("session_id") or mcp_args.get("session_id")
            if canon == "pi_spawn" and short_id:
                _insert_link_obs(
                    conn,
                    source_session_id=session_id,
                    event_id=event_id,
                    tool_call_id=tc_id,
                    channel="mcp.pi",
                    obs_kind="mcp_spawn",
                    target_harness="pi",
                    alias=str(short_id),
                    occurred_at=occurred_at,
                    payload={
                        "name": mcp_args.get("name"),
                        "cwd": mcp_args.get("cwd"),
                        "model": mcp_args.get("model"),
                        "resume_from": mcp_args.get("resume_from"),
                        "message": str(mcp_args.get("message"))[:4096] if mcp_args.get("message") else None,
                    },
                )
            session_file = (parsed or {}).get("session_file")
            if short_id and session_file:
                _insert_link_obs(
                    conn,
                    source_session_id=session_id,
                    event_id=event_id,
                    tool_call_id=tc_id,
                    channel="mcp.pi",
                    obs_kind="mcp_session_file",
                    target_harness="pi",
                    target_path=str(session_file),
                    alias=str(short_id),
                    occurred_at=occurred_at,
                    payload={"log_file": (parsed or {}).get("log_file")},
                )
            return

        if tname == "run_command":
            cmd = str(args.get("CommandLine") or "")
            if "forge-agent-start" in cmd:
                kv = {m.group(1): m.group(2) for m in _HERDR_KV_RE.finditer(body)}
                if kv.get("session"):
                    _insert_link_obs(
                        conn,
                        source_session_id=session_id,
                        event_id=event_id,
                        tool_call_id=tc_id,
                        channel="herdr",
                        obs_kind="spawn_receipt",
                        target_harness=_norm_herdr_kind(kv.get("kind")),
                        target_native_id=kv["session"].strip(),
                        alias=kv.get("agent"),
                        occurred_at=occurred_at,
                        payload={"terminal": kv.get("terminal"), "raw_kind": kv.get("kind")},
                    )
            elif "bico-ai-agent-launch" in cmd:
                bm = _BICO_SESSION_ID_RE.search(body)
                if bm:
                    _insert_link_obs(
                        conn,
                        source_session_id=session_id,
                        event_id=event_id,
                        tool_call_id=tc_id,
                        channel="bico.remote",
                        obs_kind="spawn_receipt",
                        target_harness="bico-agent",
                        target_native_id=bm.group(1).strip(),
                        occurred_at=occurred_at,
                    )
