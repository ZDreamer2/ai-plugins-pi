"""Cross-harness session link graph resolution for ai-sessions."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from .db import upsert_session

_PI_FILENAME_UUID_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\.jsonl$"
)


def _extract_pi_uuid_from_path(path_str: str | None) -> str | None:
    if not path_str:
        return None
    m = _PI_FILENAME_UUID_RE.search(path_str)
    return m.group(1) if m else None


def _upsert_link(
    conn: sqlite3.Connection,
    *,
    from_session_id: int,
    from_uid: str,
    to_session_id: int,
    to_uid: str,
    kind: str,
    channel: str,
    trigger_event_id: int | None,
    tool_call_id: int | None,
    occurred_at: int | None,
    resolution: str = "confirmed",
    confidence: float | None = 1.0,
    metadata: dict[str, Any] | None = None,
    dedup_key: str = "0",
) -> int:
    uid = f"{from_uid}->{to_uid}|{kind}|{channel}|{dedup_key}"
    meta_json = json.dumps(metadata, ensure_ascii=False) if metadata else None
    conn.execute(
        """
        INSERT INTO session_links(
            uid, from_session_id, to_session_id, kind, channel,
            trigger_event_id, tool_call_id, occurred_at,
            resolution, confidence, metadata_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(uid) DO UPDATE SET
            trigger_event_id = COALESCE(excluded.trigger_event_id, session_links.trigger_event_id),
            tool_call_id = COALESCE(excluded.tool_call_id, session_links.tool_call_id),
            occurred_at = COALESCE(excluded.occurred_at, session_links.occurred_at),
            resolution = CASE
                WHEN session_links.resolution = 'confirmed' THEN 'confirmed'
                ELSE excluded.resolution
            END,
            confidence = COALESCE(MAX(session_links.confidence, excluded.confidence), excluded.confidence),
            metadata_json = COALESCE(excluded.metadata_json, session_links.metadata_json)
        """,
        (
            uid,
            from_session_id,
            to_session_id,
            kind,
            channel,
            trigger_event_id,
            tool_call_id,
            occurred_at,
            resolution,
            confidence,
            meta_json,
        ),
    )
    row = conn.execute("SELECT id FROM session_links WHERE uid = ?", (uid,)).fetchone()
    assert row is not None
    return int(row[0])


def _add_evidence(
    conn: sqlite3.Connection,
    *,
    link_id: int,
    event_id: int | None,
    source_id: int | None,
    evidence_kind: str,
    method: str,
    confidence: float | None = 1.0,
    details: dict[str, Any] | None = None,
) -> None:
    details_json = json.dumps(details, ensure_ascii=False) if details else None
    conn.execute(
        """
        INSERT OR IGNORE INTO session_link_evidence(
            link_id, event_id, source_id, evidence_kind, method, confidence, details_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (link_id, event_id, source_id, evidence_kind, method, confidence, details_json),
    )


def _session_uid_map(conn: sqlite3.Connection) -> dict[int, str]:
    return {int(r["id"]): str(r["uid"]) for r in conn.execute("SELECT id, uid FROM sessions").fetchall()}


def resolve_links(conn: sqlite3.Connection) -> dict[str, int]:
    """Reconcile link_observations into session_links and session_link_evidence."""
    counts = {"links_upserted": 0, "stubs_created": 0, "unresolved_mcp_spawns": 0}
    uid_by_id = _session_uid_map(conn)

    # 1. Pre-index mcp.pi session_file receipts by (source_session_id, short_id)
    mcp_file_by_key: dict[tuple[int, str], tuple[str, int | None]] = {}
    for r in conn.execute(
        """
        SELECT source_session_id, alias, target_path, event_id
        FROM link_observations
        WHERE channel = 'mcp.pi' AND obs_kind = 'mcp_session_file' AND alias IS NOT NULL AND target_path IS NOT NULL
        """
    ).fetchall():
        mcp_file_by_key[(int(r["source_session_id"]), str(r["alias"]))] = (
            str(r["target_path"]),
            int(r["event_id"]) if r["event_id"] is not None else None,
        )

    # Pre-index existing Pi sessions for fallback matching of unclosed mcp.pi spawns
    pi_sessions = conn.execute(
        "SELECT id, uid, native_id, title, cwd, started_at FROM sessions WHERE harness = 'pi' AND is_stub = 0"
    ).fetchall()

    # Track resolved mcp.pi target session by (source_session_id, short_id)
    mcp_target_by_key: dict[tuple[int, str], tuple[int, str, str, float]] = {}

    # 2. Resolve agy.native and pi.native and bico.remote direct observations
    direct_obs = conn.execute(
        """
        SELECT id, source_session_id, event_id, tool_call_id, channel, obs_kind,
               target_harness, target_native_id, target_path, alias, occurred_at, payload_json
        FROM link_observations
        WHERE channel IN ('agy.native', 'pi.native', 'bico.remote')
        ORDER BY id ASC
        """
    ).fetchall()

    for r in direct_obs:
        src_sid = int(r["source_session_id"])
        src_uid = uid_by_id.get(src_sid)
        if not src_uid:
            continue
        channel = str(r["channel"])
        obs_kind = str(r["obs_kind"])
        payload = json.loads(r["payload_json"]) if r["payload_json"] else {}

        if channel == "pi.native" and obs_kind == "parent_session_path":
            parent_uuid = _extract_pi_uuid_from_path(r["target_path"])
            if not parent_uuid:
                continue
            parent_sid, parent_uid = upsert_session(conn, harness="pi", native_id=parent_uuid, is_stub=1)
            uid_by_id[parent_sid] = parent_uid
            link_id = _upsert_link(
                conn,
                from_session_id=parent_sid,
                from_uid=parent_uid,
                to_session_id=src_sid,
                to_uid=src_uid,
                kind="fork",
                channel="pi.native",
                trigger_event_id=r["event_id"],
                tool_call_id=r["tool_call_id"],
                occurred_at=r["occurred_at"],
                resolution="confirmed",
                confidence=1.0,
                metadata={"parent_session_path": r["target_path"]},
                dedup_key="fork",
            )
            _add_evidence(
                conn,
                link_id=link_id,
                event_id=r["event_id"],
                source_id=None,
                evidence_kind="pi_parent_session_path",
                method="pi_header",
                details={"parent_session_path": r["target_path"]},
            )
            counts["links_upserted"] += 1
            continue

        target_native = r["target_native_id"]
        target_harness = r["target_harness"] or ("agy" if channel == "agy.native" else "pi")
        if not target_native:
            continue
        namespace = "crm" if channel == "bico.remote" else "local"
        existed = conn.execute(
            "SELECT id FROM sessions WHERE harness = ? AND namespace = ? AND native_id = ?",
            (target_harness, namespace, target_native),
        ).fetchone()
        target_sid, target_uid = upsert_session(
            conn,
            harness=target_harness,
            namespace=namespace,
            native_id=str(target_native),
            is_stub=1,
        )
        if existed is None:
            counts["stubs_created"] += 1
        uid_by_id[target_sid] = target_uid

        ev_kind = {
            "summary_parent": "agy_summary_parent",
            "spawn_receipt": f"{channel}_spawn_receipt",
            "nested_subagent": "pi_nested_dir",
        }.get(obs_kind, obs_kind)
        link_id = _upsert_link(
            conn,
            from_session_id=src_sid,
            from_uid=src_uid,
            to_session_id=target_sid,
            to_uid=target_uid,
            kind="spawn",
            channel=channel,
            trigger_event_id=r["event_id"],
            tool_call_id=r["tool_call_id"],
            occurred_at=r["occurred_at"],
            resolution="confirmed",
            confidence=1.0,
            metadata=payload or None,
            dedup_key="spawn",
        )
        _add_evidence(
            conn,
            link_id=link_id,
            event_id=r["event_id"],
            source_id=None,
            evidence_kind=ev_kind,
            method="deterministic",
            details=payload or None,
        )
        counts["links_upserted"] += 1

    # 3. Resolve mcp.pi spawns and prompts
    mcp_spawns = conn.execute(
        """
        SELECT id, source_session_id, event_id, tool_call_id, alias, occurred_at, payload_json
        FROM link_observations
        WHERE channel = 'mcp.pi' AND obs_kind = 'mcp_spawn'
        ORDER BY id ASC
        """
    ).fetchall()

    for r in mcp_spawns:
        src_sid = int(r["source_session_id"])
        src_uid = uid_by_id.get(src_sid)
        short_id = str(r["alias"] or "")
        if not src_uid or not short_id:
            continue
        payload = json.loads(r["payload_json"]) if r["payload_json"] else {}

        target_sid: int | None = None
        target_uid: str | None = None
        resolution = "confirmed"
        confidence = 1.0
        close_event_id: int | None = None
        session_file: str | None = None

        file_hit = mcp_file_by_key.get((src_sid, short_id))
        if file_hit:
            session_file, close_event_id = file_hit
            pi_uuid = _extract_pi_uuid_from_path(session_file)
            if pi_uuid:
                existed = conn.execute(
                    "SELECT id FROM sessions WHERE harness = 'pi' AND namespace = 'local' AND native_id = ?",
                    (pi_uuid,),
                ).fetchone()
                target_sid, target_uid = upsert_session(
                    conn,
                    harness="pi",
                    native_id=pi_uuid,
                    cwd=payload.get("cwd"),
                    title=payload.get("name"),
                    is_stub=1,
                )
                if existed is None:
                    counts["stubs_created"] += 1
                uid_by_id[target_sid] = target_uid

        # Fallback: match unclosed mcp.pi spawn by (name + cwd + close timestamp)
        if target_sid is None:
            spawn_name = payload.get("name")
            spawn_cwd = payload.get("cwd")
            spawn_ts = r["occurred_at"]
            best: tuple[int, sqlite3.Row] | None = None
            for ps in pi_sessions:
                if spawn_cwd and ps["cwd"] and ps["cwd"] != spawn_cwd:
                    continue
                if spawn_name and ps["title"] and ps["title"] == spawn_name:
                    diff = abs((ps["started_at"] or 0) - (spawn_ts or 0))
                    if spawn_ts is None or ps["started_at"] is None or diff <= 120_000:
                        if best is None or diff < best[0]:
                            best = (diff, ps)
            if best is not None:
                ps = best[1]
                target_sid = int(ps["id"])
                target_uid = str(ps["uid"])
                resolution = "inferred"
                confidence = 0.85

        if target_sid is None or target_uid is None:
            counts["unresolved_mcp_spawns"] += 1
            continue

        mcp_target_by_key[(src_sid, short_id)] = (target_sid, target_uid, resolution, confidence)
        link_meta = dict(payload)
        link_meta["mcp_session_id"] = short_id
        if session_file:
            link_meta["session_file"] = session_file

        link_id = _upsert_link(
            conn,
            from_session_id=src_sid,
            from_uid=src_uid,
            to_session_id=target_sid,
            to_uid=target_uid,
            kind="spawn",
            channel="mcp.pi",
            trigger_event_id=r["event_id"],
            tool_call_id=r["tool_call_id"],
            occurred_at=r["occurred_at"],
            resolution=resolution,
            confidence=confidence,
            metadata=link_meta,
            dedup_key=f"mcp:{short_id}",
        )
        _add_evidence(
            conn,
            link_id=link_id,
            event_id=r["event_id"],
            source_id=None,
            evidence_kind="pi_spawn_receipt",
            method="mcp_pi",
            confidence=confidence,
            details={"mcp_session_id": short_id, "name": payload.get("name")},
        )
        if close_event_id is not None:
            _add_evidence(
                conn,
                link_id=link_id,
                event_id=close_event_id,
                source_id=None,
                evidence_kind="pi_close_session_file",
                method="mcp_pi",
                confidence=1.0,
                details={"session_file": session_file},
            )
        counts["links_upserted"] += 1

        # Optional resume_from fork link
        resume_from = payload.get("resume_from")
        if isinstance(resume_from, str):
            res_uuid = _extract_pi_uuid_from_path(resume_from)
            if res_uuid:
                res_sid, res_uid = upsert_session(conn, harness="pi", native_id=res_uuid, is_stub=1)
                uid_by_id[res_sid] = res_uid
                _upsert_link(
                    conn,
                    from_session_id=res_sid,
                    from_uid=res_uid,
                    to_session_id=target_sid,
                    to_uid=target_uid,
                    kind="resume",
                    channel="mcp.pi",
                    trigger_event_id=r["event_id"],
                    tool_call_id=r["tool_call_id"],
                    occurred_at=r["occurred_at"],
                    resolution="confirmed",
                    confidence=1.0,
                    metadata={"resume_from": resume_from},
                    dedup_key=f"resume:{short_id}",
                )
                counts["links_upserted"] += 1

    # Resolve mcp.pi follow-up prompts
    for r in conn.execute(
        """
        SELECT id, source_session_id, event_id, tool_call_id, alias, occurred_at, payload_json
        FROM link_observations
        WHERE channel = 'mcp.pi' AND obs_kind = 'mcp_prompt'
        ORDER BY id ASC
        """
    ).fetchall():
        src_sid = int(r["source_session_id"])
        src_uid = uid_by_id.get(src_sid)
        short_id = str(r["alias"] or "")
        target_info = mcp_target_by_key.get((src_sid, short_id))
        if not src_uid or not target_info:
            continue
        target_sid, target_uid, resolution, confidence = target_info
        payload = json.loads(r["payload_json"]) if r["payload_json"] else {}
        _upsert_link(
            conn,
            from_session_id=src_sid,
            from_uid=src_uid,
            to_session_id=target_sid,
            to_uid=target_uid,
            kind="prompt",
            channel="mcp.pi",
            trigger_event_id=r["event_id"],
            tool_call_id=r["tool_call_id"],
            occurred_at=r["occurred_at"],
            resolution=resolution,
            confidence=confidence,
            metadata=payload or None,
            dedup_key=f"prompt:{r['event_id'] or r['id']}",
        )
        counts["links_upserted"] += 1

    # 4. Resolve Herdr spawns & prompts
    herdr_spawns_by_alias: dict[tuple[int, str], list[tuple[int, int, str]]] = {}
    for r in conn.execute(
        """
        SELECT id, source_session_id, event_id, tool_call_id, target_harness,
               target_native_id, alias, occurred_at, payload_json
        FROM link_observations
        WHERE channel = 'herdr' AND obs_kind = 'spawn_receipt'
        ORDER BY COALESCE(occurred_at, 0) ASC, id ASC
        """
    ).fetchall():
        src_sid = int(r["source_session_id"])
        src_uid = uid_by_id.get(src_sid)
        target_native = r["target_native_id"]
        if not src_uid or not target_native:
            continue
        target_harness = str(r["target_harness"] or "unknown")
        existed = conn.execute(
            "SELECT id FROM sessions WHERE harness = ? AND namespace = 'local' AND native_id = ?",
            (target_harness, target_native),
        ).fetchone()
        target_sid, target_uid = upsert_session(
            conn,
            harness=target_harness,
            native_id=str(target_native),
            is_stub=1,
        )
        if existed is None:
            counts["stubs_created"] += 1
        uid_by_id[target_sid] = target_uid

        payload = json.loads(r["payload_json"]) if r["payload_json"] else {}
        if r["alias"]:
            payload["alias"] = r["alias"]
            herdr_spawns_by_alias.setdefault((src_sid, str(r["alias"])), []).append(
                (int(r["occurred_at"] or 0), target_sid, target_uid)
            )

        link_id = _upsert_link(
            conn,
            from_session_id=src_sid,
            from_uid=src_uid,
            to_session_id=target_sid,
            to_uid=target_uid,
            kind="spawn",
            channel="herdr",
            trigger_event_id=r["event_id"],
            tool_call_id=r["tool_call_id"],
            occurred_at=r["occurred_at"],
            resolution="confirmed",
            confidence=1.0,
            metadata=payload or None,
            dedup_key=f"herdr:{r['alias'] or r['id']}",
        )
        _add_evidence(
            conn,
            link_id=link_id,
            event_id=r["event_id"],
            source_id=None,
            evidence_kind="herdr_identity_card",
            method="deterministic",
            details=payload or None,
        )
        counts["links_upserted"] += 1

    # Match forge-agent-prompt to latest spawn of same (source_session_id, alias)
    for r in conn.execute(
        """
        SELECT id, source_session_id, event_id, tool_call_id, alias, occurred_at, payload_json
        FROM link_observations
        WHERE channel = 'herdr' AND obs_kind = 'prompt' AND alias IS NOT NULL
        ORDER BY COALESCE(occurred_at, 0) ASC, id ASC
        """
    ).fetchall():
        src_sid = int(r["source_session_id"])
        src_uid = uid_by_id.get(src_sid)
        candidates = herdr_spawns_by_alias.get((src_sid, str(r["alias"])))
        if not src_uid or not candidates:
            continue
        ts = int(r["occurred_at"] or 0)
        chosen = candidates[0]
        for cand in candidates:
            if cand[0] <= ts or ts == 0:
                chosen = cand
        _, target_sid, target_uid = chosen
        payload = json.loads(r["payload_json"]) if r["payload_json"] else {}
        payload["alias"] = r["alias"]
        _upsert_link(
            conn,
            from_session_id=src_sid,
            from_uid=src_uid,
            to_session_id=target_sid,
            to_uid=target_uid,
            kind="prompt",
            channel="herdr",
            trigger_event_id=r["event_id"],
            tool_call_id=r["tool_call_id"],
            occurred_at=r["occurred_at"],
            resolution="confirmed",
            confidence=0.95,
            metadata=payload,
            dedup_key=f"herdr_prompt:{r['event_id'] or r['id']}",
        )
        counts["links_upserted"] += 1

    conn.commit()
    return counts
