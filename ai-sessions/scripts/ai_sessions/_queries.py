"""Agent-first analytical queries over sessions.db (+ attached retrospectives.db)."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ._normalize import format_utc_iso


def _resolve_session_row(conn: sqlite3.Connection, ref: str) -> sqlite3.Row:
    """Resolve an exact session uid, native_id, or unambiguous prefix."""
    row = conn.execute(
        "SELECT * FROM sessions WHERE uid = ? OR native_id = ?",
        (ref, ref),
    ).fetchone()
    if row is not None:
        return row
    like = f"%{ref}%"
    matches = conn.execute(
        "SELECT * FROM sessions WHERE uid LIKE ? OR native_id LIKE ? ORDER BY last_event_at DESC LIMIT 5",
        (like, like),
    ).fetchall()
    if not matches:
        raise ValueError(f"Session not found: {ref!r}")
    if len(matches) > 1:
        uids = ", ".join(str(m["uid"]) for m in matches)
        raise ValueError(f"Ambiguous session reference {ref!r}; matches: {uids}")
    return matches[0]


def _local_hour(epoch_ms: int, tz_offset_min: int | None) -> int:
    if tz_offset_min is not None:
        return int(((epoch_ms // 1000) + tz_offset_min * 60) // 3600) % 24
    return datetime.fromtimestamp(epoch_ms / 1000.0).hour


def query_summary(
    conn: sqlite3.Connection,
    *,
    since_ms: int | None = None,
    project: str | None = None,
    harness: str | None = None,
    human_only: bool = False,
) -> dict[str, Any]:
    """High-level summary of sessions, models, skills, delegations, and time-of-day activity."""
    where = ["is_stub = 0"]
    params: list[Any] = []
    if since_ms is not None:
        where.append("COALESCE(last_event_at, started_at) >= ?")
        params.append(since_ms)
    if project:
        where.append("project_key = ?")
        params.append(project)
    if harness:
        where.append("harness = ?")
        params.append(harness)
    if human_only:
        where.append("initiator = 'human'")
    clause = " AND ".join(where)

    sessions = conn.execute(f"SELECT * FROM v_sessions_summary WHERE {clause}", params).fetchall()
    session_ids = [int(r["id"]) for r in sessions]

    by_harness_init: dict[str, int] = Counter()
    by_workspace: dict[str, int] = Counter()
    durations: list[int] = []
    totals = {
        "sessions": len(sessions),
        "user_messages": 0,
        "assistant_messages": 0,
        "tool_calls": 0,
        "tool_errors": 0,
        "compactions": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cost_usd": 0.0,
    }
    for s in sessions:
        by_harness_init[f"{s['harness']}:{s['initiator']}"] += 1
        ws_key = f"{s['project_key'] or 'unknown'} ({s['workspace_label'] or '?'})"
        by_workspace[ws_key] += 1
        totals["user_messages"] += int(s["user_messages"] or 0)
        totals["assistant_messages"] += int(s["assistant_messages"] or 0)
        totals["tool_calls"] += int(s["tool_calls"] or 0)
        totals["tool_errors"] += int(s["tool_errors"] or 0)
        totals["compactions"] += int(s["compactions"] or 0)
        totals["input_tokens"] += int(s["input_tokens"] or 0)
        totals["output_tokens"] += int(s["output_tokens"] or 0)
        totals["cache_read_tokens"] += int(s["cache_read_tokens"] or 0)
        if s["cost_micros"] is not None:
            totals["cost_usd"] += int(s["cost_micros"]) / 1_000_000.0
        if s["duration_ms"] is not None and int(s["duration_ms"]) >= 0:
            durations.append(int(s["duration_ms"]))

    totals["cost_usd"] = round(totals["cost_usd"], 4)
    durations.sort()
    duration_stats: dict[str, Any] = {}
    if durations:
        n = len(durations)
        duration_stats = {
            "count": n,
            "median_sec": round(durations[n // 2] / 1000.0, 1),
            "p90_sec": round(durations[min(n - 1, int(n * 0.9))] / 1000.0, 1),
            "max_sec": round(durations[-1] / 1000.0, 1),
        }

    models_out: list[dict[str, Any]] = []
    skills_out: list[dict[str, Any]] = []
    links_out: list[dict[str, Any]] = []
    hour_hist: Counter[int] = Counter()

    if session_ids:
        placeholders = ",".join("?" for _ in session_ids)
        for r in conn.execute(
            f"""
            SELECT
                COALESCE(model, 'unknown') AS model,
                COALESCE(thinking_level, '-') AS thinking_level,
                COUNT(*) AS calls,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(cache_read_tokens) AS cache_read_tokens,
                SUM(reported_cost_micros) AS cost_micros
            FROM model_usage
            WHERE session_id IN ({placeholders})
            GROUP BY model, thinking_level
            ORDER BY calls DESC
            LIMIT 15
            """,
            session_ids,
        ).fetchall():
            in_t = int(r["input_tokens"] or 0)
            cr_t = int(r["cache_read_tokens"] or 0)
            denom = in_t + cr_t
            models_out.append(
                {
                    "model": r["model"],
                    "thinking_level": r["thinking_level"],
                    "calls": r["calls"],
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "cache_read_tokens": r["cache_read_tokens"],
                    "cache_hit_pct": round((cr_t / denom) * 100.0, 1) if denom > 0 else None,
                    "cost_usd": round(int(r["cost_micros"]) / 1_000_000.0, 4)
                    if r["cost_micros"] is not None
                    else None,
                }
            )

        for r in conn.execute(
            f"""
            SELECT name, COALESCE(subcommand, '') AS subcommand, kind, COUNT(*) AS count
            FROM skill_invocations
            WHERE session_id IN ({placeholders})
            GROUP BY name, subcommand, kind
            ORDER BY count DESC
            LIMIT 20
            """,
            session_ids,
        ).fetchall():
            skills_out.append(dict(r))

        for r in conn.execute(
            f"""
            SELECT channel, kind, resolution, COUNT(*) AS count
            FROM session_links
            WHERE from_session_id IN ({placeholders}) OR to_session_id IN ({placeholders})
            GROUP BY channel, kind, resolution
            ORDER BY count DESC
            """,
            session_ids + session_ids,
        ).fetchall():
            links_out.append(dict(r))

        # Time-of-day distribution of human prompts (or all user prompts)
        for r in conn.execute(
            f"""
            SELECT occurred_at, tz_offset_min
            FROM v_human_prompts
            WHERE session_id IN ({placeholders}) AND occurred_at IS NOT NULL
              AND (sender_kind = 'human' OR ? = 0)
            """,
            [*session_ids, 1 if human_only else 0],
        ).fetchall():
            hour_hist[_local_hour(int(r["occurred_at"]), r["tz_offset_min"])] += 1

    return {
        "totals": totals,
        "by_harness_initiator": dict(by_harness_init.most_common()),
        "by_workspace": dict(by_workspace.most_common(15)),
        "durations": duration_stats,
        "models": models_out,
        "top_skills": skills_out,
        "delegation_links": links_out,
        "activity_by_hour": {f"{h:02d}": hour_hist[h] for h in sorted(hour_hist)},
    }


def query_prompts(
    conn: sqlite3.Connection,
    *,
    since_ms: int | None = None,
    kind: str = "all",
    sender: str = "human",
    project: str | None = None,
    harness: str | None = None,
    limit: int = 100,
    group_repeats: bool = False,
) -> dict[str, Any]:
    """Query clean prompts, optionally grouped by exact and template repetition."""
    where = ["clean_text != ''"]
    params: list[Any] = []
    if since_ms is not None:
        where.append("occurred_at >= ?")
        params.append(since_ms)
    if sender != "all":
        where.append("COALESCE(sender_kind, 'unknown') = ?")
        params.append(sender)
    if project:
        where.append("project_key = ?")
        params.append(project)
    if harness:
        where.append("harness = ?")
        params.append(harness)
    if kind == "initial":
        where.append("turn_index = 0")
    elif kind == "followup":
        where.append("turn_index > 0")
    elif kind == "steering":
        where.append("(clean_text LIKE 'STEERING: %' OR json_extract(metadata_json, '$.steering') = 1)")

    clause = " AND ".join(where)
    rows = conn.execute(
        f"""
        SELECT
            session_uid, harness, project_key, workspace_label,
            seq, turn_index, occurred_at, tz_offset_min, line_no, step_index,
            clean_text, normalized_hash, template_text, template_hash,
            sender_kind, attribution_method
        FROM v_human_prompts
        WHERE {clause}
        ORDER BY occurred_at DESC, seq DESC
        """,
        params,
    ).fetchall()

    result: dict[str, Any] = {"total_matched": len(rows)}

    if group_repeats:
        exact_groups: dict[str, list[sqlite3.Row]] = {}
        tmpl_groups: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            exact_groups.setdefault(str(r["normalized_hash"]), []).append(r)
            if r["template_hash"]:
                tmpl_groups.setdefault(str(r["template_hash"]), []).append(r)

        result["exact_repeats"] = [
            {
                "count": len(grp),
                "distinct_sessions": len({str(x["session_uid"]) for x in grp}),
                "sample": str(grp[0]["clean_text"])[:300],
                "session_uids": sorted({str(x["session_uid"]) for x in grp})[:8],
            }
            for grp in sorted(exact_groups.values(), key=lambda g: len(g), reverse=True)
            if len(grp) >= 2
        ][:25]

        result["template_repeats"] = [
            {
                "count": len(grp),
                "distinct_sessions": len({str(x["session_uid"]) for x in grp}),
                "template": str(grp[0]["template_text"])[:300],
                "examples": [str(x["clean_text"])[:200] for x in grp[:3]],
                "session_uids": sorted({str(x["session_uid"]) for x in grp})[:8],
            }
            for grp in sorted(tmpl_groups.values(), key=lambda g: len(g), reverse=True)
            if len(grp) >= 2
        ][:25]

    result["prompts"] = [
        {
            "session_uid": r["session_uid"],
            "harness": r["harness"],
            "workspace": r["workspace_label"] or r["project_key"],
            "turn_index": r["turn_index"],
            "ref": f"step:{r['step_index']}" if r["step_index"] is not None else f"line:{r['line_no']}",
            "at": format_utc_iso(r["occurred_at"], r["tz_offset_min"]),
            "sender": r["sender_kind"],
            "text": str(r["clean_text"])[:500],
        }
        for r in rows[:limit]
    ]
    return result


def query_tools(
    conn: sqlite3.Connection,
    *,
    since_ms: int | None = None,
    harness: str | None = None,
    project: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Tool usage, shell command heads, error rates, retry loops, file hotspots, and output bloat."""
    where = ["s.is_stub = 0"]
    params: list[Any] = []
    if since_ms is not None:
        where.append("COALESCE(s.last_event_at, s.started_at) >= ?")
        params.append(since_ms)
    if harness:
        where.append("s.harness = ?")
        params.append(harness)
    if project:
        where.append("w.project_key = ?")
        params.append(project)
    clause = " AND ".join(where)

    sids = [
        int(r[0])
        for r in conn.execute(
            f"SELECT s.id FROM sessions s LEFT JOIN workspaces w ON w.id = s.workspace_id WHERE {clause}",
            params,
        ).fetchall()
    ]
    if not sids:
        return {"by_tool": [], "shell_heads": [], "retry_loops": [], "top_files_read": [], "top_files_edited": [], "largest_outputs": [], "slowest_calls": []}

    ph = ",".join("?" for _ in sids)

    by_tool = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                tc.capability,
                tc.canonical_name,
                COUNT(DISTINCT tc.id) AS calls,
                SUM(CASE WHEN tr.is_error = 1 OR (tr.exit_code IS NOT NULL AND tr.exit_code != 0) THEN 1 ELSE 0 END) AS errors,
                ROUND(AVG(tr.duration_ms), 0) AS avg_duration_ms,
                SUM(tr.output_bytes) AS total_output_bytes
            FROM tool_calls tc
            LEFT JOIN tool_results tr ON tr.tool_call_id = tc.id
            WHERE tc.session_id IN ({ph})
            GROUP BY tc.capability, tc.canonical_name
            ORDER BY calls DESC
            LIMIT ?
            """,
            [*sids, limit],
        ).fetchall()
    ]

    shell_heads = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                COALESCE(sc.command_head, 'unknown') AS command_head,
                COUNT(*) AS calls,
                SUM(CASE WHEN tr.is_error = 1 OR (tr.exit_code IS NOT NULL AND tr.exit_code != 0) THEN 1 ELSE 0 END) AS errors,
                ROUND(AVG(tr.duration_ms), 0) AS avg_duration_ms
            FROM shell_commands sc
            LEFT JOIN tool_results tr ON tr.tool_call_id = sc.tool_call_id
            WHERE sc.session_id IN ({ph})
            GROUP BY command_head
            ORDER BY calls DESC
            LIMIT ?
            """,
            [*sids, limit],
        ).fetchall()
    ]

    top_files_read = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                COALESCE(fa.relative_path, fa.raw_path) AS path,
                COUNT(*) AS reads,
                COUNT(DISTINCT fa.session_id) AS sessions
            FROM file_accesses fa
            WHERE fa.session_id IN ({ph}) AND fa.operation = 'read'
            GROUP BY path
            ORDER BY reads DESC
            LIMIT ?
            """,
            [*sids, limit],
        ).fetchall()
    ]

    top_files_edited = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                COALESCE(fa.relative_path, fa.raw_path) AS path,
                COUNT(*) AS edits,
                COUNT(DISTINCT fa.session_id) AS sessions
            FROM file_accesses fa
            WHERE fa.session_id IN ({ph}) AND fa.operation IN ('edit', 'write')
            GROUP BY path
            ORDER BY edits DESC
            LIMIT ?
            """,
            [*sids, limit],
        ).fetchall()
    ]

    # Detect consecutive failed tool calls of the same (canonical_name, command_head) within a session
    err_seq_rows = conn.execute(
        f"""
        SELECT
            s.uid AS session_uid,
            tc.canonical_name,
            sc.command_head,
            tr.is_error,
            tr.exit_code,
            tr.error_text
        FROM tool_calls tc
        JOIN sessions s ON s.id = tc.session_id
        LEFT JOIN shell_commands sc ON sc.tool_call_id = tc.id
        LEFT JOIN tool_results tr ON tr.tool_call_id = tc.id
        WHERE tc.session_id IN ({ph})
        ORDER BY tc.session_id ASC, tc.id ASC
        """,
        sids,
    ).fetchall()

    retry_loops: list[dict[str, Any]] = []
    cur_key: tuple[str, str, str | None] | None = None
    cur_streak = 0
    cur_err: str | None = None
    for r in err_seq_rows:
        failed = (r["is_error"] == 1) or (r["exit_code"] is not None and int(r["exit_code"]) != 0)
        key = (str(r["session_uid"]), str(r["canonical_name"]), r["command_head"])
        if failed:
            if key == cur_key:
                cur_streak += 1
            else:
                if cur_key is not None and cur_streak >= 2:
                    retry_loops.append(
                        {
                            "session_uid": cur_key[0],
                            "tool": cur_key[1],
                            "command_head": cur_key[2],
                            "consecutive_failures": cur_streak,
                            "sample_error": (cur_err or "")[:200],
                        }
                    )
                cur_key = key
                cur_streak = 1
                cur_err = r["error_text"]
        else:
            if cur_key is not None and cur_streak >= 2:
                retry_loops.append(
                    {
                        "session_uid": cur_key[0],
                        "tool": cur_key[1],
                        "command_head": cur_key[2],
                        "consecutive_failures": cur_streak,
                        "sample_error": (cur_err or "")[:200],
                    }
                )
            cur_key = None
            cur_streak = 0
            cur_err = None
    if cur_key is not None and cur_streak >= 2:
        retry_loops.append(
            {
                "session_uid": cur_key[0],
                "tool": cur_key[1],
                "command_head": cur_key[2],
                "consecutive_failures": cur_streak,
                "sample_error": (cur_err or "")[:200],
            }
        )
    retry_loops.sort(key=lambda x: int(x["consecutive_failures"]), reverse=True)

    largest_outputs = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                s.uid AS session_uid,
                COALESCE(tc.canonical_name, tr.tool_name) AS tool,
                sc.command_head,
                tr.output_bytes,
                tr.duration_ms
            FROM tool_results tr
            JOIN sessions s ON s.id = tr.session_id
            LEFT JOIN tool_calls tc ON tc.id = tr.tool_call_id
            LEFT JOIN shell_commands sc ON sc.tool_call_id = tc.id
            WHERE tr.session_id IN ({ph}) AND tr.output_bytes IS NOT NULL
            ORDER BY tr.output_bytes DESC
            LIMIT 10
            """,
            sids,
        ).fetchall()
    ]

    slowest_calls = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                s.uid AS session_uid,
                COALESCE(tc.canonical_name, tr.tool_name) AS tool,
                sc.command_head,
                tr.duration_ms,
                tr.exit_code
            FROM tool_results tr
            JOIN sessions s ON s.id = tr.session_id
            LEFT JOIN tool_calls tc ON tc.id = tr.tool_call_id
            LEFT JOIN shell_commands sc ON sc.tool_call_id = tc.id
            WHERE tr.session_id IN ({ph}) AND tr.duration_ms IS NOT NULL
            ORDER BY tr.duration_ms DESC
            LIMIT 10
            """,
            sids,
        ).fetchall()
    ]

    return {
        "by_tool": by_tool,
        "shell_heads": shell_heads,
        "retry_loops": retry_loops[:limit],
        "top_files_read": top_files_read,
        "top_files_edited": top_files_edited,
        "largest_outputs": largest_outputs,
        "slowest_calls": slowest_calls,
    }


def query_friction(
    conn: sqlite3.Connection,
    *,
    since_ms: int | None = None,
    harness: str | None = None,
    project: str | None = None,
    human_only: bool = False,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Rank outlier sessions by transparent heuristic friction score."""
    where = ["is_stub = 0"]
    params: list[Any] = []
    if since_ms is not None:
        where.append("COALESCE(last_event_at, started_at) >= ?")
        params.append(since_ms)
    if harness:
        where.append("harness = ?")
        params.append(harness)
    if project:
        where.append("project_key = ?")
        params.append(project)
    if human_only:
        where.append("initiator = 'human'")
    clause = " AND ".join(where)

    rows = conn.execute(f"SELECT * FROM v_sessions_summary WHERE {clause}", params).fetchall()
    scored: list[dict[str, Any]] = []
    for r in rows:
        followups = max(0, int(r["user_messages"] or 0) - 1)
        errors = int(r["tool_errors"] or 0)
        compactions = int(r["compactions"] or 0)
        score = followups * 2 + errors * 3 + compactions * 5
        if score == 0:
            continue
        sample_errs = [
            str(e["error_text"])[:160]
            for e in conn.execute(
                "SELECT error_text FROM v_tool_errors WHERE session_uid = ? AND error_text IS NOT NULL LIMIT 3",
                (r["uid"],),
            ).fetchall()
        ]
        scored.append(
            {
                "friction_score": score,
                "session_uid": r["uid"],
                "harness": r["harness"],
                "initiator": r["initiator"],
                "workspace": r["workspace_label"] or r["project_key"],
                "title": r["title"],
                "started_at": format_utc_iso(r["started_at"]),
                "duration_sec": round(int(r["duration_ms"]) / 1000.0, 1) if r["duration_ms"] is not None else None,
                "followups": followups,
                "tool_calls": r["tool_calls"],
                "tool_errors": errors,
                "compactions": compactions,
                "cost_usd": round(int(r["cost_micros"]) / 1_000_000.0, 4) if r["cost_micros"] is not None else None,
                "sample_errors": sample_errs,
            }
        )
    scored.sort(key=lambda x: int(x["friction_score"]), reverse=True)
    return scored[:limit]


def query_graph(conn: sqlite3.Connection, session_ref: str) -> dict[str, Any]:
    """Return ancestors and descendants of a session across all link channels."""
    root = _resolve_session_row(conn, session_ref)
    root_id = int(root["id"])

    visited: set[int] = {root_id}
    frontier: list[int] = [root_id]
    edges: dict[int, dict[str, Any]] = {}

    # BFS both directions with cycle protection
    while frontier and len(visited) < 200:
        ph = ",".join("?" for _ in frontier)
        link_rows = conn.execute(
            f"""
            SELECT
                sl.id, sl.uid, sl.from_session_id, sl.to_session_id,
                sl.kind, sl.channel, sl.occurred_at, sl.resolution, sl.confidence, sl.metadata_json,
                sf.uid AS from_uid, st.uid AS to_uid
            FROM session_links sl
            JOIN sessions sf ON sf.id = sl.from_session_id
            JOIN sessions st ON st.id = sl.to_session_id
            WHERE sl.from_session_id IN ({ph}) OR sl.to_session_id IN ({ph})
            """,
            frontier + frontier,
        ).fetchall()
        next_frontier: list[int] = []
        for lr in link_rows:
            lid = int(lr["id"])
            if lid not in edges:
                edges[lid] = {
                    "from_uid": lr["from_uid"],
                    "to_uid": lr["to_uid"],
                    "kind": lr["kind"],
                    "channel": lr["channel"],
                    "resolution": lr["resolution"],
                    "confidence": lr["confidence"],
                    "at": format_utc_iso(lr["occurred_at"]),
                }
            for nid in (int(lr["from_session_id"]), int(lr["to_session_id"])):
                if nid not in visited:
                    visited.add(nid)
                    next_frontier.append(nid)
        frontier = next_frontier

    ph = ",".join("?" for _ in visited)
    nodes = [
        {
            "uid": r["uid"],
            "harness": r["harness"],
            "initiator": r["initiator"],
            "title": r["title"],
            "cwd": r["cwd"],
            "is_stub": bool(r["is_stub"]),
            "started_at": format_utc_iso(r["started_at"]),
            "user_messages": r["user_messages"],
            "tool_calls": r["tool_calls"],
            "tool_errors": r["tool_errors"],
            "cost_usd": round(int(r["cost_micros"]) / 1_000_000.0, 4) if r["cost_micros"] is not None else None,
        }
        for r in conn.execute(
            f"SELECT * FROM v_sessions_summary WHERE id IN ({ph}) ORDER BY started_at ASC",
            list(visited),
        ).fetchall()
    ]

    return {
        "focus_uid": root["uid"],
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": sorted(edges.values(), key=lambda e: e["at"] or ""),
    }


def query_drill(
    conn: sqlite3.Connection,
    session_ref: str,
    *,
    seq_start: int | None = None,
    seq_end: int | None = None,
    max_chars: int = 400,
    raw_line: int | None = None,
) -> dict[str, Any]:
    """Return a compact readable trace of one session, or direct byte-offset raw line."""
    srow = _resolve_session_row(conn, session_ref)
    sid = int(srow["id"])

    if raw_line is not None:
        ev = conn.execute(
            """
            SELECT e.line_no, e.step_index, e.byte_offset, e.byte_length, src.path
            FROM events e
            JOIN sources src ON src.id = e.source_id
            WHERE e.session_id = ? AND (e.line_no = ? OR e.step_index = ?)
            LIMIT 1
            """,
            (sid, raw_line, raw_line),
        ).fetchone()
        if ev is None:
            raise ValueError(f"Line/step {raw_line} not found in session {srow['uid']}")
        p = Path(str(ev["path"]))
        if not p.exists():
            raise FileNotFoundError(f"Source file no longer exists: {p}")
        with p.open("rb") as fh:
            fh.seek(int(ev["byte_offset"] or 0))
            raw_bytes = fh.read(int(ev["byte_length"] or 0))
        return {
            "session_uid": srow["uid"],
            "source_path": str(p),
            "line_no": ev["line_no"],
            "step_index": ev["step_index"],
            "raw": raw_bytes.decode("utf-8", errors="replace"),
        }

    where = ["e.session_id = ?"]
    params: list[Any] = [sid]
    if seq_start is not None:
        where.append("e.seq >= ?")
        params.append(seq_start)
    if seq_end is not None:
        where.append("e.seq <= ?")
        params.append(seq_end)

    events = conn.execute(
        f"""
        SELECT e.id, e.seq, e.kind, e.native_kind, e.occurred_at, e.tz_offset_min,
               e.line_no, e.step_index, e.duration_ms
        FROM events e
        WHERE {' AND '.join(where)}
        ORDER BY e.seq ASC
        """,
        params,
    ).fetchall()

    trace: list[dict[str, Any]] = []
    for ev in events:
        eid = int(ev["id"])
        item: dict[str, Any] = {
            "seq": ev["seq"],
            "ref": f"step:{ev['step_index']}" if ev["step_index"] is not None else f"line:{ev['line_no']}",
            "kind": ev["kind"],
            "at": format_utc_iso(ev["occurred_at"], ev["tz_offset_min"]),
        }
        msg = conn.execute(
            """
            SELECT m.id, m.role, m.body, m.model, m.thinking_level,
                   pt.clean_text, pa.sender_kind, pa.method
            FROM messages m
            LEFT JOIN prompt_texts pt ON pt.message_id = m.id
            LEFT JOIN prompt_attributions pa ON pa.message_id = m.id AND pa.status = 'accepted'
            WHERE m.event_id = ?
            LIMIT 1
            """,
            (eid,),
        ).fetchone()
        if msg is not None:
            if msg["role"] == "system":
                continue
            item["role"] = msg["role"]
            if msg["sender_kind"]:
                item["sender"] = msg["sender_kind"]
            if msg["model"]:
                item["model"] = msg["model"]
            text = msg["clean_text"] if msg["role"] == "user" and msg["clean_text"] is not None else msg["body"]
            if text:
                item["text"] = str(text)[:max_chars]

            tcs = conn.execute(
                """
                SELECT tc.canonical_name, tc.capability, sc.command_head, sc.command,
                       fa.relative_path, fa.raw_path, fa.operation,
                       tr.is_error, tr.exit_code, tr.duration_ms, tr.error_text
                FROM tool_calls tc
                LEFT JOIN shell_commands sc ON sc.tool_call_id = tc.id
                LEFT JOIN file_accesses fa ON fa.tool_call_id = tc.id
                LEFT JOIN tool_results tr ON tr.tool_call_id = tc.id
                WHERE tc.event_id = ?
                ORDER BY tc.ordinal ASC
                """,
                (eid,),
            ).fetchall()
            if tcs:
                item["tools"] = [
                    {
                        "name": t["canonical_name"],
                        "target": t["relative_path"] or t["raw_path"] or t["command_head"] or (t["command"] or "")[:80] or None,
                        "err": bool(t["is_error"] == 1 or (t["exit_code"] is not None and int(t["exit_code"]) != 0)),
                        "exit_code": t["exit_code"],
                        "ms": t["duration_ms"],
                        "error_excerpt": str(t["error_text"])[:160] if t["error_text"] else None,
                    }
                    for t in tcs
                ]
            trace.append(item)
        elif ev["kind"] == "tool_result":
            # Only surface unmatched or errored tool results directly (matched ones are inline on assistant call)
            tr = conn.execute(
                "SELECT tool_call_id, tool_name, is_error, exit_code, error_text FROM tool_results WHERE event_id = ? LIMIT 1",
                (eid,),
            ).fetchone()
            if tr is not None and tr["tool_call_id"] is None:
                item["unmatched_result"] = {
                    "tool": tr["tool_name"],
                    "is_error": tr["is_error"],
                    "exit_code": tr["exit_code"],
                    "error": str(tr["error_text"])[:200] if tr["error_text"] else None,
                }
                trace.append(item)
        elif ev["kind"] in ("compaction", "model_change", "thinking_level_change", "branch_summary", "session_info"):
            trace.append(item)

    summary = conn.execute("SELECT * FROM v_sessions_summary WHERE id = ?", (sid,)).fetchone()
    return {
        "session": dict(summary) if summary else dict(srow),
        "trace_count": len(trace),
        "trace": trace,
    }


def query_search(
    conn: sqlite3.Connection,
    query: str,
    *,
    scope: str = "user",
    since_ms: int | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Full-text FTS5 search over user prompts, agent prose, shell commands, or tool errors."""
    if scope in ("user", "agent", "messages"):
        fts_query = f"user_body:({query})" if scope == "user" else (f"agent_body:({query})" if scope == "agent" else query)
        where_since = "AND e.occurred_at >= ?" if since_ms is not None else ""
        params: list[Any] = [fts_query]
        if since_ms is not None:
            params.append(since_ms)
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT
                s.uid AS session_uid, s.harness, m.role, e.seq, e.line_no, e.step_index,
                e.occurred_at, e.tz_offset_min,
                COALESCE(pt.clean_text, m.body) AS text
            FROM message_fts f
            JOIN messages m ON m.id = f.rowid
            JOIN events e ON e.id = m.event_id
            JOIN sessions s ON s.id = m.session_id
            LEFT JOIN prompt_texts pt ON pt.message_id = m.id
            WHERE message_fts MATCH ? {where_since}
            ORDER BY bm25(message_fts)
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [
            {
                "session_uid": r["session_uid"],
                "harness": r["harness"],
                "role": r["role"],
                "ref": f"step:{r['step_index']}" if r["step_index"] is not None else f"line:{r['line_no']}",
                "at": format_utc_iso(r["occurred_at"], r["tz_offset_min"]),
                "excerpt": str(r["text"] or "")[:300],
            }
            for r in rows
        ]

    if scope == "commands":
        where_since = "AND e.occurred_at >= ?" if since_ms is not None else ""
        params = [query]
        if since_ms is not None:
            params.append(since_ms)
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT s.uid AS session_uid, s.harness, sc.command_head, sc.command,
                   e.seq, e.line_no, e.step_index, e.occurred_at, e.tz_offset_min
            FROM command_fts f
            JOIN shell_commands sc ON sc.id = f.rowid
            JOIN tool_calls tc ON tc.id = sc.tool_call_id
            JOIN events e ON e.id = tc.event_id
            JOIN sessions s ON s.id = sc.session_id
            WHERE command_fts MATCH ? {where_since}
            ORDER BY bm25(command_fts)
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [
            {
                "session_uid": r["session_uid"],
                "harness": r["harness"],
                "command_head": r["command_head"],
                "ref": f"step:{r['step_index']}" if r["step_index"] is not None else f"line:{r['line_no']}",
                "at": format_utc_iso(r["occurred_at"], r["tz_offset_min"]),
                "command": str(r["command"])[:300],
            }
            for r in rows
        ]

    if scope == "errors":
        where_since = "AND e.occurred_at >= ?" if since_ms is not None else ""
        params = [query]
        if since_ms is not None:
            params.append(since_ms)
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT s.uid AS session_uid, s.harness, tr.tool_name, tr.exit_code, tr.error_text,
                   e.seq, e.line_no, e.step_index, e.occurred_at, e.tz_offset_min
            FROM error_fts f
            JOIN tool_results tr ON tr.id = f.rowid
            JOIN events e ON e.id = tr.event_id
            JOIN sessions s ON s.id = tr.session_id
            WHERE error_fts MATCH ? {where_since}
            ORDER BY bm25(error_fts)
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [
            {
                "session_uid": r["session_uid"],
                "harness": r["harness"],
                "tool": r["tool_name"],
                "exit_code": r["exit_code"],
                "ref": f"step:{r['step_index']}" if r["step_index"] is not None else f"line:{r['line_no']}",
                "at": format_utc_iso(r["occurred_at"], r["tz_offset_min"]),
                "error": str(r["error_text"])[:300],
            }
            for r in rows
        ]

    raise ValueError(f"Unsupported search scope: {scope!r}")


def query_sql(conn: sqlite3.Connection, sql: str, *, limit: int = 200) -> dict[str, Any]:
    """Run a read-only SQL query against sessions.db (with retro attached)."""
    first_word = sql.strip().split(None, 1)[0].upper() if sql.strip() else ""
    if first_word not in ("SELECT", "WITH", "EXPLAIN", "PRAGMA"):
        raise ValueError("Only read-only SELECT/WITH/EXPLAIN/PRAGMA queries are allowed.")
    cur = conn.execute(sql)
    cols = [d[0] for d in (cur.description or [])]
    fetched = cur.fetchmany(limit + 1)
    truncated = len(fetched) > limit
    rows = [dict(zip(cols, row)) for row in fetched[:limit]]
    return {"columns": cols, "row_count": len(rows), "truncated": truncated, "rows": rows}
