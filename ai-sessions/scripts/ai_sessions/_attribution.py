"""Per-message prompt authorship attribution for ai-sessions."""

from __future__ import annotations

import json
import sqlite3
from typing import Any


def _norm_snippet(text: str) -> str:
    return " ".join(text.strip().lower().split())


def resolve_attributions(conn: sqlite3.Connection) -> dict[str, int]:
    """Assign accepted prompt_attributions for every user-role message (preserving manual overrides)."""
    counts = {"human": 0, "session": 0, "system": 0, "unknown": 0, "preserved_manual": 0}

    manual_msg_ids = {
        int(r[0])
        for r in conn.execute(
            "SELECT message_id FROM prompt_attributions WHERE method = 'manual' AND status = 'accepted'"
        ).fetchall()
    }
    counts["preserved_manual"] = len(manual_msg_ids)

    conn.execute("DELETE FROM prompt_attributions WHERE method != 'manual'")

    # 1. Preload AGY human_history hashes by (harness, conversation_native_id)
    history_by_conv: dict[tuple[str, str], set[str]] = {}
    history_hashes_global: dict[str, set[str]] = {}
    for r in conn.execute(
        "SELECT harness, conversation_native_id, normalized_hash FROM human_history"
    ).fetchall():
        h = str(r["harness"])
        nh = str(r["normalized_hash"])
        history_hashes_global.setdefault(h, set()).add(nh)
        if r["conversation_native_id"]:
            history_by_conv.setdefault((h, str(r["conversation_native_id"])), set()).add(nh)

    # 2. Preload inbound spawn/parent links and prompt links per target session
    inbound_spawns: dict[int, list[sqlite3.Row]] = {}
    inbound_prompts: dict[int, list[sqlite3.Row]] = {}
    for r in conn.execute(
        """
        SELECT id, from_session_id, to_session_id, kind, channel, occurred_at, confidence, metadata_json
        FROM session_links
        WHERE resolution != 'rejected'
        ORDER BY COALESCE(occurred_at, 0) ASC, id ASC
        """
    ).fetchall():
        to_sid = int(r["to_session_id"])
        if r["kind"] in ("spawn", "parent", "delegate", "coordinate"):
            inbound_spawns.setdefault(to_sid, []).append(r)
        elif r["kind"] in ("prompt", "message"):
            inbound_prompts.setdefault(to_sid, []).append(r)

    # 3. Iterate all user messages with their session metadata & prompt_texts
    rows = conn.execute(
        """
        SELECT
            m.id AS message_id,
            m.session_id,
            s.harness,
            s.native_id,
            s.metadata_json AS session_meta,
            e.seq,
            e.occurred_at,
            pt.clean_text,
            pt.normalized_text,
            pt.normalized_hash
        FROM messages m
        JOIN events e ON e.id = m.event_id
        JOIN sessions s ON s.id = m.session_id
        JOIN prompt_texts pt ON pt.message_id = m.id
        WHERE m.role = 'user'
        ORDER BY m.session_id ASC, e.seq ASC, m.ordinal ASC
        """
    ).fetchall()

    turn_counter: dict[int, int] = {}

    for r in rows:
        mid = int(r["message_id"])
        if mid in manual_msg_ids:
            continue
        sid = int(r["session_id"])
        turn_idx = turn_counter.get(sid, 0)
        turn_counter[sid] = turn_idx + 1

        harness = str(r["harness"])
        native_id = str(r["native_id"])
        norm_hash = str(r["normalized_hash"])
        norm_text = str(r["normalized_text"] or "")
        s_meta = json.loads(r["session_meta"]) if r["session_meta"] else {}
        spawns = inbound_spawns.get(sid, [])
        prompts = inbound_prompts.get(sid, [])

        sender_kind = "unknown"
        sender_sid: int | None = None
        link_id: int | None = None
        channel: str | None = None
        method = "unresolved"
        confidence = 0.5
        evidence: dict[str, Any] = {}

        # Rule 1: Exact AGY history.jsonl match on (conversationId, normalized_hash)
        if norm_hash in history_by_conv.get((harness, native_id), ()):
            sender_kind = "human"
            channel = "cli"
            method = "agy_history_match"
            confidence = 1.0
            evidence = {"matched": "conversation_id+hash"}

        # Rule 2: Inbound mcp.pi spawn -> programmatic Pi MCP task
        elif any(sp["channel"] == "mcp.pi" for sp in spawns):
            sp = next(sp for sp in spawns if sp["channel"] == "mcp.pi")
            sender_kind = "session"
            sender_sid = int(sp["from_session_id"])
            link_id = int(sp["id"])
            channel = "mcp.pi"
            method = "mcp_pi_spawn"
            confidence = float(sp["confidence"] or 0.95)
            evidence = {"spawn_link_id": link_id}

        # Rule 3: Inbound Herdr spawn -> match driver prompt vs human step-in
        elif any(sp["channel"] == "herdr" for sp in spawns):
            sp = next(sp for sp in spawns if sp["channel"] == "herdr")
            herdr_prompts = [p for p in prompts if p["channel"] == "herdr"]
            matched_prompt = None
            probe = norm_text[:80]
            if probe:
                for hp in herdr_prompts:
                    hmeta = json.loads(hp["metadata_json"]) if hp["metadata_json"] else {}
                    raw_args = _norm_snippet(str(hmeta.get("raw_args") or ""))
                    if probe in raw_args or (len(raw_args) >= 16 and raw_args[:80] in norm_text):
                        matched_prompt = hp
                        break
            if matched_prompt is not None:
                sender_kind = "session"
                sender_sid = int(matched_prompt["from_session_id"])
                link_id = int(matched_prompt["id"])
                channel = "herdr"
                method = "herdr_prompt_match"
                confidence = 0.95
                evidence = {"prompt_link_id": link_id}
            elif turn_idx == 0:
                sender_kind = "session"
                sender_sid = int(sp["from_session_id"])
                link_id = int(sp["id"])
                channel = "herdr"
                method = "herdr_spawn_first_turn"
                confidence = 0.85
                evidence = {"spawn_link_id": link_id}
            elif herdr_prompts:
                # We observed Driver prompts on this Herdr session, and this follow-up did not match any
                sender_kind = "human"
                channel = "herdr_pane"
                method = "herdr_human_step_in"
                confidence = 0.7
                evidence = {"spawn_link_id": int(sp["id"]), "observed_driver_prompts": len(herdr_prompts)}
            else:
                sender_kind = "unknown"
                channel = "herdr"
                method = "herdr_unmatched"
                confidence = 0.4
                evidence = {"spawn_link_id": int(sp["id"])}

        # Rule 4: Native subagent (AGY or Pi)
        elif any(sp["channel"] in ("agy.native", "pi.native") for sp in spawns) or bool(
            s_meta.get("non_top_level")
        ):
            sp_nat = next((sp for sp in spawns if sp["channel"] in ("agy.native", "pi.native")), None)
            sender_kind = "session"
            sender_sid = int(sp_nat["from_session_id"]) if sp_nat is not None else None
            link_id = int(sp_nat["id"]) if sp_nat is not None else None
            channel = str(sp_nat["channel"]) if sp_nat is not None else f"{harness}.native"
            method = "native_subagent"
            confidence = 0.95
            evidence = {"non_top_level": bool(s_meta.get("non_top_level"))}

        # Rule 5: Top-level session with no inbound orchestration link
        elif harness == "agy":
            # Secondary history match (e.g. history entry lacked conversationId)
            if norm_hash in history_hashes_global.get("agy", ()):
                sender_kind = "human"
                channel = "cli"
                method = "agy_history_hash_match"
                confidence = 0.9
            else:
                sender_kind = "human"
                channel = "cli"
                method = "top_level_default"
                confidence = 0.8
        elif harness == "pi":
            sender_kind = "human"
            channel = "cli"
            method = "top_level_default"
            confidence = 0.75

        conn.execute(
            """
            INSERT INTO prompt_attributions(
                message_id, sender_kind, sender_session_id, link_id,
                channel, method, confidence, status, evidence_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?)
            """,
            (
                mid,
                sender_kind,
                sender_sid,
                link_id,
                channel,
                method,
                confidence,
                json.dumps(evidence, ensure_ascii=False) if evidence else None,
            ),
        )
        counts[sender_kind] = counts.get(sender_kind, 0) + 1

    conn.commit()
    return counts
