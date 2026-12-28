"""Durable retrospective intelligence CRUD helpers (retrospectives.db)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ._normalize import now_ms


def start_run(
    conn: sqlite3.Connection,
    *,
    kind: str = "retro",
    model: str | None = None,
    prompt_version: str | None = None,
    window_start: int | None = None,
    window_end: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> int:
    """Create a new analysis_runs record in retrospectives.db (attached as retro or direct)."""
    prefix = _retro_prefix(conn)
    cur = conn.execute(
        f"""
        INSERT INTO {prefix}analysis_runs(
            kind, model, prompt_version, window_start, window_end,
            started_at, status, metadata_json
        )
        VALUES (?, ?, ?, ?, ?, ?, 'running', ?)
        """,
        (
            kind,
            model,
            prompt_version,
            window_start,
            window_end,
            now_ms(),
            json.dumps(metadata, ensure_ascii=False) if metadata else None,
        ),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str = "completed",
    summary_md: str | None = None,
) -> dict[str, Any]:
    """Finalize an analysis_runs record."""
    prefix = _retro_prefix(conn)
    finished = now_ms()
    conn.execute(
        f"UPDATE {prefix}analysis_runs SET finished_at = ?, status = ?, summary_md = COALESCE(?, summary_md) WHERE id = ?",
        (finished, status, summary_md, run_id),
    )
    conn.commit()
    return {"run_id": run_id, "status": status, "finished_at": finished}


def add_annotation(
    conn: sqlite3.Connection,
    *,
    target_kind: str,
    target_uid: str,
    facet: str,
    value: Any,
    run_id: int | None = None,
    confidence: float | None = None,
    explanation: str | None = None,
    content_hash: str | None = None,
) -> int:
    """Insert an analytical annotation in retrospectives.db."""
    prefix = _retro_prefix(conn)
    cur = conn.execute(
        f"""
        INSERT INTO {prefix}annotations(
            run_id, target_kind, target_uid, facet, value_json,
            confidence, explanation, target_content_hash, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            target_kind,
            target_uid,
            facet,
            json.dumps(value, ensure_ascii=False),
            confidence,
            explanation,
            content_hash,
            now_ms(),
        ),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def upsert_pattern(
    conn: sqlite3.Connection,
    *,
    key: str,
    title: str,
    description: str,
    category: str,
    status: str = "open",
    recommendation: str | None = None,
) -> int:
    """Create or update a named recurring pattern."""
    prefix = _retro_prefix(conn)
    ts = now_ms()
    conn.execute(
        f"""
        INSERT INTO {prefix}patterns(key, title, description, category, status, recommendation, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            title = excluded.title,
            description = excluded.description,
            category = excluded.category,
            status = excluded.status,
            recommendation = COALESCE(excluded.recommendation, patterns.recommendation),
            updated_at = excluded.updated_at
        """,
        (key, title, description, category, status, recommendation, ts, ts),
    )
    row = conn.execute(f"SELECT id FROM {prefix}patterns WHERE key = ?", (key,)).fetchone()
    conn.commit()
    assert row is not None
    return int(row[0])


def link_pattern_occurrence(
    conn: sqlite3.Connection,
    *,
    pattern_key: str,
    target_kind: str,
    target_uid: str,
    run_id: int | None = None,
    confidence: float | None = None,
    quote: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> int:
    """Attach an evidence occurrence to an existing pattern."""
    prefix = _retro_prefix(conn)
    prow = conn.execute(f"SELECT id FROM {prefix}patterns WHERE key = ?", (pattern_key,)).fetchone()
    if prow is None:
        raise ValueError(f"Unknown pattern key: {pattern_key!r}")
    pattern_id = int(prow[0])
    conn.execute(
        f"""
        INSERT INTO {prefix}pattern_occurrences(
            pattern_id, run_id, target_kind, target_uid, confidence, quote, evidence_json, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(pattern_id, target_kind, target_uid) DO UPDATE SET
            run_id = COALESCE(excluded.run_id, pattern_occurrences.run_id),
            confidence = COALESCE(excluded.confidence, pattern_occurrences.confidence),
            quote = COALESCE(excluded.quote, pattern_occurrences.quote),
            evidence_json = COALESCE(excluded.evidence_json, pattern_occurrences.evidence_json)
        """,
        (
            pattern_id,
            run_id,
            target_kind,
            target_uid,
            confidence,
            quote,
            json.dumps(evidence, ensure_ascii=False) if evidence else None,
            now_ms(),
        ),
    )
    row = conn.execute(
        f"SELECT id FROM {prefix}pattern_occurrences WHERE pattern_id = ? AND target_kind = ? AND target_uid = ?",
        (pattern_id, target_kind, target_uid),
    ).fetchone()
    conn.commit()
    assert row is not None
    return int(row[0])


def list_patterns(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """List tracked patterns with occurrence counts and sample quotes."""
    prefix = _retro_prefix(conn)
    where = []
    params: list[Any] = []
    if status:
        where.append("p.status = ?")
        params.append(status)
    if category:
        where.append("p.category = ?")
        params.append(category)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    rows = conn.execute(
        f"""
        SELECT
            p.id, p.key, p.title, p.description, p.category, p.status,
            p.recommendation, p.created_at, p.updated_at,
            COUNT(po.id) AS occurrence_count
        FROM {prefix}patterns p
        LEFT JOIN {prefix}pattern_occurrences po ON po.pattern_id = p.id
        {clause}
        GROUP BY p.id
        ORDER BY occurrence_count DESC, p.updated_at DESC
        """,
        params,
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        samples = conn.execute(
            f"""
            SELECT target_kind, target_uid, quote, evidence_json
            FROM {prefix}pattern_occurrences
            WHERE pattern_id = ?
            ORDER BY created_at DESC
            LIMIT 5
            """,
            (r["id"],),
        ).fetchall()
        out.append(
            {
                "key": r["key"],
                "title": r["title"],
                "description": r["description"],
                "category": r["category"],
                "status": r["status"],
                "recommendation": r["recommendation"],
                "occurrence_count": r["occurrence_count"],
                "samples": [
                    {
                        "target_kind": s["target_kind"],
                        "target_uid": s["target_uid"],
                        "quote": s["quote"],
                        "evidence": json.loads(s["evidence_json"]) if s["evidence_json"] else None,
                    }
                    for s in samples
                ],
            }
        )
    return out


def set_override(
    conn: sqlite3.Connection,
    *,
    target_kind: str,
    target_uid: str,
    facet: str,
    value: Any,
    reason: str | None = None,
) -> dict[str, Any]:
    """Record a manual override in retrospectives.db."""
    prefix = _retro_prefix(conn)
    ts = now_ms()
    conn.execute(
        f"""
        INSERT INTO {prefix}manual_overrides(target_kind, target_uid, facet, value_json, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(target_kind, target_uid, facet) DO UPDATE SET
            value_json = excluded.value_json,
            reason = excluded.reason,
            created_at = excluded.created_at
        """,
        (target_kind, target_uid, facet, json.dumps(value, ensure_ascii=False), reason, ts),
    )
    conn.commit()
    return {
        "target_kind": target_kind,
        "target_uid": target_uid,
        "facet": facet,
        "value": value,
        "reason": reason,
    }


def _retro_prefix(conn: sqlite3.Connection) -> str:
    dbs = {str(r[1]) for r in conn.execute("PRAGMA database_list").fetchall()}
    return "retro." if "retro" in dbs else ""
