"""Project Pi coding-agent JSONL transcripts into the sessions database."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from stat import S_ISREG
from typing import Any, BinaryIO

from .._normalize import (
    NORMALIZER_VERSION,
    PromptNormalization,
    classify_tool,
    make_relative_path,
    normalize_prompt,
    normalize_workspace,
    now_ms,
    parse_shell_command,
    parse_slash_command,
    parse_timestamp_ms,
    sha256_hex,
)
from .._redact import REDACTED, redact_text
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

_ENTRY_KINDS = {
    "message", "model_change", "thinking_level_change", "compaction",
    "branch_summary", "custom_message", "session_info",
}
_FORGE_PROMPT = re.compile(r'''\bforge-agent-prompt['"]?\s+([\w-]+)\s+(.+)''', re.DOTALL)
_SECRET_KEY = re.compile(r"(?:token|secret|password|passwd|api[_-]?key|authorization)$", re.I)


def _checkpoint(stream: BinaryIO, offset: int) -> str | None:
    """Fingerprint the last committed chunk, never the active writer's partial line."""
    if not offset:
        return None
    length = min(offset, 4096)
    stream.seek(offset - length)
    return hashlib.sha256(stream.read(length)).hexdigest()


def _bounded(text: str) -> str:
    return text[:65536].encode("utf-8")[:65536].decode("utf-8", errors="ignore")


def _redact_args(value: Any) -> Any:
    # Redact before JSON escaping so quotes and newlines cannot mask credentials.
    if isinstance(value, dict):
        return {k: REDACTED if _SECRET_KEY.search(k) else _redact_args(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_args(v) for v in value]
    return redact_text(value) if isinstance(value, str) else value


class PiAdapter:
    """Ingest each Pi file and its byte checkpoint in one transaction."""

    harness = "pi"
    adapter_version = "1"

    def sync(self, conn: sqlite3.Connection, options: SyncOptions) -> SyncStats:
        stats = SyncStats(harness=self.harness)
        root = options.roots.get("pi", Path.home() / ".pi" / "agent" / "sessions").absolute()
        for path in root.rglob("*.jsonl"):
            if "subagent-artifacts" in path.parts:
                continue
            stats.files_scanned += 1
            try:
                if not path.exists():
                    self._failure(conn, path, "broken_link", None)
                    stats.files_broken += 1
                    continue
                inserted = self._sync_file(conn, root, path, options)
                if inserted is None:
                    stats.files_skipped += 1
                    continue
                stats.files_synced += 1
                stats.sessions_upserted += int(inserted > 0)
                stats.events_inserted += inserted
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, sqlite3.IntegrityError) as exc:
                error = (redact_text(f"{type(exc).__name__}: {exc}") or "")[:512]
                self._failure(conn, path, "error", error)
                stats.warnings.append(f"{path}: {error}")
        return stats

    def _sync_file(
        self, conn: sqlite3.Connection, root: Path, path: Path, options: SyncOptions,
    ) -> int | None:
        """Return the number of inserted events, or None when skipping a file."""
        stat = path.stat()
        if not S_ISREG(stat.st_mode):
            return None
        if not options.full_rebuild and options.since_ms is not None and stat.st_mtime_ns < options.since_ms * 1_000_000:
            return None
        source = conn.execute("SELECT * FROM sources WHERE path = ?", (str(path),)).fetchone()
        with path.open("rb") as stream:
            reset = (
                options.full_rebuild or source is None or source["status"] != "ok"
                or source["adapter_version"] != self.adapter_version
                or stat.st_size < source["size_bytes"]
                or _checkpoint(stream, source["committed_offset"]) != source["checkpoint_hash"]
            )
            if not reset and (stat.st_size, stat.st_mtime_ns) == (source["size_bytes"], source["mtime_ns"]):
                return None
            with conn:
                conn.execute(
                    """INSERT INTO sources(harness, kind, path, real_path, size_bytes, mtime_ns,
                                           adapter_version, last_synced_at)
                       VALUES ('pi', 'jsonl', ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(path) DO UPDATE SET real_path=excluded.real_path,
                           size_bytes=excluded.size_bytes, mtime_ns=excluded.mtime_ns,
                           adapter_version=excluded.adapter_version, last_synced_at=excluded.last_synced_at,
                           status='ok', error_text=NULL""",
                    (str(path), str(path.resolve()), stat.st_size, stat.st_mtime_ns, self.adapter_version, now_ms()),
                )
                if not source:
                    source = conn.execute("SELECT * FROM sources WHERE path = ?", (str(path),)).fetchone()
                return _ingest(conn, stream, path.relative_to(root), source, reset)

    def _failure(self, conn: sqlite3.Connection, path: Path, status: str, error: str | None) -> None:
        with conn:
            conn.execute(
                """INSERT INTO sources(harness, kind, path, adapter_version, status, error_text, last_synced_at)
                   VALUES ('pi', 'jsonl', ?, ?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET status=excluded.status, error_text=excluded.error_text,
                       last_synced_at=excluded.last_synced_at""",
                (str(path), self.adapter_version, status, error, now_ms()),
            )


def _ingest(conn: sqlite3.Connection, stream: BinaryIO, path: Path, source: sqlite3.Row, reset: bool) -> int:
    source_id = source["id"]
    session = None
    if source["committed_offset"]:
        session = conn.execute("SELECT * FROM sessions WHERE source_id=?", (source_id,)).fetchone()
    if reset and session:
        sid = session["id"]
        delete_session_fts(conn, sid)
        # Observations cascade with their evidence event, including nested links
        # owned by the parent but evidenced by this child's session header.
        conn.execute("DELETE FROM events WHERE session_id=?", (sid,))
        conn.execute(
            """UPDATE sessions SET title=NULL, started_at=NULL, last_event_at=NULL,
               cwd=NULL, workspace_id=NULL, source_id=NULL, is_stub=1 WHERE id=?""", (sid,),
        )
        session = None

    offset = source["committed_offset"] if session else 0
    line = first_line = source["committed_line"] if session else 0
    stream.seek(offset)
    for raw in stream:
        if not raw.endswith(b"\n"):
            break
        entry = json.loads(raw)
        line += 1
        if not session:
            if entry.get("type") != "session" or not entry.get("id"):
                raise ValueError("Missing Pi session header")
            cwd = entry.get("cwd")
            root, project, label = normalize_workspace(cwd)
            workspace = upsert_workspace(conn, root, project, label) if root else None
            sid, _ = upsert_session(
                conn, harness="pi", native_id=entry["id"], cwd=cwd, workspace_id=workspace,
                started_at=parse_timestamp_ms(entry.get("timestamp"))[0], source_id=source_id,
            )
            session = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        _entry(conn, session, entry, path, line, offset, len(raw))
        offset += len(raw)

    if session and line > first_line:
        conn.execute(
            """UPDATE sessions SET last_event_at=(SELECT MAX(occurred_at) FROM events WHERE session_id=?)
               WHERE id=?""", (session["id"], session["id"]),
        )
    conn.execute(
        "UPDATE sources SET committed_offset=?, committed_line=?, checkpoint_hash=? WHERE id=?",
        (offset, line, _checkpoint(stream, offset), source_id),
    )
    return line - first_line


def _entry(
    conn: sqlite3.Connection, session: sqlite3.Row, entry: dict[str, Any],
    path: Path, line: int, offset: int, length: int,
) -> None:
    sid = session["id"]
    native = entry.get("type")
    msg = entry.get("message", {}) if native == "message" else {}
    kind = native if native in _ENTRY_KINDS else "unknown"
    if native == "session":
        kind = "session_start"
    elif msg.get("role") == "toolResult":
        kind = "tool_result"
    ts, tz = parse_timestamp_ms(entry.get("timestamp", msg.get("timestamp")))
    uid = make_event_uid(session["uid"], entry.get("id") or line - 1)
    keys = ("version", "provider", "modelId", "thinkingLevel", "name", "customType")
    metadata = {k: entry[k] for k in keys if k in entry}
    eid = conn.execute(
        """INSERT INTO events(uid, session_id, seq, native_id, parent_event_id, kind, native_kind,
                              occurred_at, tz_offset_min, duration_ms, source_id, line_no,
                              byte_offset, byte_length, metadata_json)
           VALUES (?, ?, ?, ?, (SELECT id FROM events WHERE session_id=? AND native_id=?),
                   ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (uid, sid, line - 1, entry.get("id"), sid, entry.get("parentId"), kind, native,
         ts, tz, msg.get("durationMs"), session["source_id"], line, offset, length,
         json.dumps(metadata, ensure_ascii=False) if metadata else None),
    ).lastrowid
    if kind == "session_start":
        if len(path.parts) >= 3:
            # Nested Pi subagents/forks live under <encoded-ws>/<timestamp>_<parent-uuid>/.../<file>.jsonl
            parent = path.parts[1].partition("_")[2]
            if parent and parent != session["native_id"]:
                parent_id, _ = upsert_session(conn, harness="pi", native_id=parent, is_stub=1)
                conn.execute(
                    """INSERT OR IGNORE INTO link_observations(source_session_id, event_id, channel, obs_kind,
                                                     target_harness, target_native_id, occurred_at)
                       VALUES (?, ?, 'pi.native', 'nested_subagent', 'pi', ?, ?)""",
                    (parent_id, eid, session["native_id"], ts),
                )
        if entry.get("parentSessionPath"):
            conn.execute(
                """INSERT INTO link_observations(source_session_id, event_id, channel, obs_kind,
                                                 target_harness, target_path, occurred_at)
                   VALUES (?, ?, 'pi.native', 'parent_session_path', 'pi', ?, ?)""",
                (sid, eid, entry["parentSessionPath"], ts),
            )
    elif kind == "session_info" and entry.get("name") is not None:
        conn.execute("UPDATE sessions SET title=? WHERE id=?", (entry["name"], sid))
    elif kind == "tool_result":
        _result(conn, sid, eid, ts, msg)
    elif kind == "message" and msg.get("role") in ("user", "assistant", "system"):
        _message(conn, session, eid, uid, ts, msg)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content or [] if b.get("type") == "text")


def _message(
    conn: sqlite3.Connection, session: sqlite3.Row, eid: int, uid: str,
    ts: int | None, msg: dict[str, Any],
) -> None:
    sid, role = session["id"], msg["role"]
    content = msg.get("content")
    blocks = content if isinstance(content, list) and role == "assistant" else []
    raw = _text(content)
    prompt = normalize_prompt(raw, harness="pi") if role == "user" else None
    clean = prompt.clean_text if prompt else raw
    body = None if role == "system" else _bounded(clean)
    steering = prompt and clean.startswith("STEERING: ")
    thinking = [b for b in blocks if b.get("type") == "thinking"]
    thinking_chars = sum(len(b.get("thinking") or "") for b in thinking) if thinking else None
    mid = conn.execute(
        """INSERT INTO messages(event_id, session_id, role, body, body_chars, body_hash, is_truncated,
                                thinking_present, thinking_chars, model, provider, thinking_level,
                                stop_reason, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (eid, sid, role, body, len(raw), sha256_hex(raw), body is not None and body != clean,
         bool(thinking), thinking_chars, msg.get("model"), msg.get("provider"), msg.get("thinkingLevel"),
         msg.get("stopReason"), '{"steering":true}' if steering else None),
    ).lastrowid
    if prompt:
        upsert_message_fts(conn, mid, user_body=body)
        _prompt(conn, sid, eid, mid, body, prompt)
    elif role == "assistant":
        upsert_message_fts(conn, mid, agent_body=body)
        usage = msg.get("usage") or {}
        cost = (usage.get("cost") or {}).get("total")
        conn.execute(
            """INSERT INTO model_usage(event_id, session_id, message_id, provider, model, thinking_level,
                                       input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                                       reasoning_tokens, total_tokens, reported_cost_micros, duration_ms, usage_semantics)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pi_usage_v1')""",
            (eid, sid, mid, msg.get("provider"), msg.get("model"), msg.get("thinkingLevel"),
             usage.get("input"), usage.get("output"), usage.get("cacheRead"), usage.get("cacheWrite"),
             usage.get("reasoning"), usage.get("totalTokens"), round(cost * 1_000_000) if cost is not None else None,
             msg.get("durationMs")),
        )
        calls = (b for b in blocks if b.get("type") == "toolCall")
        for ordinal, call in enumerate(calls):
            _tool(conn, session, eid, uid, mid, ts, ordinal, call)


def _prompt(
    conn: sqlite3.Connection, sid: int, eid: int, mid: int, body: str, prompt: PromptNormalization,
) -> None:
    conn.execute(
        """INSERT INTO prompt_texts(message_id, clean_text, normalized_text, normalized_hash,
                                    template_text, template_hash, removed_chars, extraction_method, normalizer_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (mid, body, _bounded(prompt.normalized_text), prompt.normalized_hash, _bounded(prompt.template_text),
         prompt.template_hash, prompt.removed_chars, prompt.extraction_method, NORMALIZER_VERSION),
    )
    for skill in prompt.extracted_skills:
        conn.execute(
            """INSERT INTO skill_invocations(event_id, session_id, message_id, kind, name,
                                             source_path, content_hash, method)
               VALUES (?, ?, ?, 'skill', ?, ?, ?, 'pi_skill_tag') ON CONFLICT DO NOTHING""",
            (eid, sid, mid, skill.name, skill.location, skill.content_hash),
        )
    slash = parse_slash_command(prompt.clean_text)
    if slash:
        conn.execute(
            """INSERT INTO skill_invocations(event_id, session_id, message_id, kind, name,
                                             subcommand, raw_name, arguments, method)
               VALUES (?, ?, ?, 'slash_command', ?, ?, ?, ?, 'slash_prefix')""",
            (eid, sid, mid, *slash),
        )


def _tool(
    conn: sqlite3.Connection, session: sqlite3.Row, eid: int, uid: str, mid: int,
    ts: int | None, ordinal: int, call: dict[str, Any],
) -> None:
    sid = session["id"]
    name = call["name"]
    args = call.get("arguments") or {}
    namespace, canonical, capability = classify_tool("pi", name, args)
    raw = json.dumps(args, ensure_ascii=False, separators=(",", ":"))
    safe = _redact_args(args)
    encoded = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > 4096:
        encoded = json.dumps({"truncated": True, "preview": encoded[:2000]}, ensure_ascii=False)
    cid = conn.execute(
        """INSERT INTO tool_calls(uid, event_id, message_id, session_id, ordinal, native_call_id,
                                  tool_name, tool_namespace, canonical_name, capability, started_at,
                                  args_json, args_hash, args_bytes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (make_tool_call_uid(uid, ordinal), eid, mid, sid, ordinal, call.get("id"), name, namespace,
         canonical, capability, ts, encoded, sha256_hex(raw), len(raw.encode())),
    ).lastrowid
    if name in ("read", "edit", "write") and safe.get("path"):
        path = safe["path"]
        absolute, relative = make_relative_path(path, session["cwd"])
        start, limit = safe.get("offset"), safe.get("limit")
        end = (start or 1) + limit - 1 if isinstance(limit, int) else None
        conn.execute(
            """INSERT INTO file_accesses(tool_call_id, session_id, operation, raw_path, absolute_path,
                                         workspace_id, relative_path, start_line, end_line)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cid, sid, name, path, absolute, session["workspace_id"], relative, start, end),
        )
        file = Path(absolute or path)
        if name == "read" and file.name == "SKILL.md":
            conn.execute(
                """INSERT INTO skill_invocations(event_id, session_id, message_id, tool_call_id,
                                                 kind, name, source_path, method)
                   VALUES (?, ?, ?, ?, 'skill_read', ?, ?, 'skill_md_read')""",
                (eid, sid, mid, cid, file.parent.name, path),
            )
    elif name == "bash" and safe.get("command"):
        command = safe["command"][:2048]
        shell = parse_shell_command(command)
        command_id = conn.execute(
            """INSERT INTO shell_commands(tool_call_id, session_id, command, cwd, executable,
                                          command_head, normalized_command, command_hash, background)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cid, sid, command, safe.get("cwd") or session["cwd"], shell.executable, shell.command_head,
             shell.normalized_command, shell.command_hash, safe.get("background")),
        ).lastrowid
        upsert_command_fts(conn, command_id, command)
        match = _FORGE_PROMPT.search(safe["command"])
        if match:
            conn.execute(
                """INSERT INTO link_observations(source_session_id, event_id, tool_call_id, channel,
                                                 obs_kind, alias, occurred_at, payload_json)
                   VALUES (?, ?, ?, 'herdr', 'prompt', ?, ?, ?)""",
                (sid, eid, cid, match[1], ts, json.dumps({"raw_args": match[2].strip()[:4096]})),
            )


def _result(conn: sqlite3.Connection, sid: int, eid: int, ts: int | None, msg: dict[str, Any]) -> None:
    native_id = msg.get("toolCallId")
    call = conn.execute(
        """SELECT tc.id, tc.tool_name, sc.command FROM tool_calls tc
           LEFT JOIN shell_commands sc ON sc.tool_call_id=tc.id
           WHERE tc.session_id=? AND tc.native_call_id=? ORDER BY tc.id DESC LIMIT 1""",
        (sid, native_id),
    ).fetchone()
    raw = _text(msg.get("content"))
    output_bytes = len(raw.encode()) if msg.get("content") is not None else None
    text = redact_text(raw) or ""
    is_error, exit_code = msg.get("isError"), msg.get("exitCode")
    error = text[:1024] if is_error or exit_code else None
    result_id = conn.execute(
        """INSERT INTO tool_results(event_id, session_id, tool_call_id, native_call_id, tool_name,
                                    is_error, exit_code, duration_ms, output_bytes, summary, error_text,
                                    match_method, match_confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (eid, sid, call["id"] if call else None, native_id, msg.get("toolName") or (call and call["tool_name"]),
         is_error, exit_code, msg.get("durationMs"), output_bytes, text[:512], error,
         "native_call_id" if call else "unmatched", 1.0 if call else None),
    ).lastrowid
    if error:
        upsert_error_fts(conn, result_id, error)
    if not call or not call["command"]:
        return
    if "forge-agent-start" in call["command"]:
        fields = dict(re.findall(r"^(agent|kind|terminal|session):[ \t]*(.+?)\s*$", text, re.M))
        if not fields.get("session"):
            return
        raw_kind = fields.get("kind")
        harness = re.split("[-_]", (raw_kind or "unknown").lower())[0]
        if harness in ("agv", "antigravity"):
            harness = "agy"
        channel, target, alias = "herdr", fields["session"], fields.get("agent")
        payload = json.dumps({"terminal": fields.get("terminal"), "raw_kind": raw_kind})
    elif "bico-ai-agent-launch" in call["command"]:
        match = re.search(r"^sessionId:\s*(\S+)", text, re.M)
        if not match:
            return
        channel, harness, target, alias, payload = "bico.remote", "bico-agent", match[1], None, None
    else:
        return
    conn.execute(
        """INSERT INTO link_observations(source_session_id, event_id, tool_call_id, channel, obs_kind,
                                         target_harness, target_native_id, alias, occurred_at, payload_json)
           VALUES (?, ?, ?, ?, 'spawn_receipt', ?, ?, ?, ?, ?)""",
        (sid, eid, call["id"], channel, harness, target, alias, ts, payload),
    )
