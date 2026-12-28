"""End-to-end tests for sync, cross-harness linking, prompt attribution, queries, and CLI."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_sessions._queries import (
    query_drill,
    query_friction,
    query_graph,
    query_prompts,
    query_search,
    query_sql,
    query_summary,
    query_tools,
)
from ai_sessions._retro import (
    add_annotation,
    finish_run,
    link_pattern_occurrence,
    list_patterns,
    start_run,
    upsert_pattern,
)
from ai_sessions._sync import run_sync
from ai_sessions.db import open_sessions_db

_CLI = Path(__file__).resolve().parents[2] / "ai-sessions"


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


class PipelineAndCliTests(unittest.TestCase):
    def test_cross_harness_links_attribution_queries_and_retro(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agy_root = Path(tmp) / "agy"
            pi_root = Path(tmp) / "pi_sessions"
            db_dir = Path(tmp) / "db"

            agy_driver = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
            pi_mcp_uuid = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
            pi_herdr_uuid = "cccccccc-cccc-cccc-cccc-cccccccccccc"
            pi_human_uuid = "dddddddd-dddd-dddd-dddd-dddddddddddd"

            ws_path = "/home/u/bico2/newbicotender.ru"
            pi_ws_dir = pi_root / "--home-u-bico2-newbicotender.ru--"
            pi_mcp_file = pi_ws_dir / f"2026-12-27T10-00-10-000Z_{pi_mcp_uuid}.jsonl"
            pi_herdr_file = pi_ws_dir / f"2026-12-27T10-01-00-000Z_{pi_herdr_uuid}.jsonl"
            pi_human_file = pi_ws_dir / f"2026-12-27T10-05-00-000Z_{pi_human_uuid}.jsonl"

            # AGY summaries + history
            agy_root.mkdir(parents=True)
            sconn = sqlite3.connect(str(agy_root / "conversation_summaries.db"))
            sconn.execute(
                """
                CREATE TABLE conversation_summaries (
                    conversation_id TEXT PRIMARY KEY,
                    title TEXT, workspace_uris TEXT, status TEXT,
                    parent_conversation_id TEXT, spawner_conversation_id TEXT,
                    nesting_depth INTEGER, non_top_level INTEGER,
                    coordinator INTEGER, killed INTEGER, last_modified_time TEXT
                )
                """
            )
            sconn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, 'IDLE', '', '', 0, 0, 0, 0, '2026-12-27T10:02:00Z')",
                (agy_driver, "Drive feature", json.dumps([f"file://{ws_path}"]),),
            )
            sconn.commit()
            sconn.close()

            _write_jsonl(
                agy_root / "history.jsonl",
                [
                    {
                        "display": "/forge drive build auth",
                        "timestamp": 1798365600000,
                        "workspace": ws_path,
                        "conversationId": agy_driver,
                        "type": "slash_command",
                    }
                ],
            )

            # AGY Driver spawns one Pi via mcp.pi and one Pi via Herdr, sends Herdr prompt, closes MCP Pi
            _write_jsonl(
                agy_root / "brain" / agy_driver / ".system_generated" / "logs" / "transcript.jsonl",
                [
                    {
                        "step_index": 0,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "status": "DONE",
                        "created_at": "2026-12-27T10:00:00Z",
                        "content": "<USER_REQUEST>\n/forge drive build auth\n</USER_REQUEST>",
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "created_at": "2026-12-27T10:00:05Z",
                        "model": "gemini-4-neon-high",
                        "input_tokens": 1000,
                        "output_tokens": 100,
                        "tool_calls": [
                            {
                                "name": "call_mcp_tool",
                                "args": {
                                    "ServerName": '"pi"',
                                    "ToolName": '"pi_spawn"',
                                    "Arguments": json.dumps({"cwd": ws_path, "name": "astra-rev", "message": "Review auth"}),
                                },
                            },
                            {
                                "name": "run_command",
                                "args": {"CommandLine": '"forge-agent-start worker1 pi"'},
                            },
                        ],
                    },
                    {
                        "step_index": 2,
                        "source": "MODEL",
                        "type": "GENERIC",
                        "status": "DONE",
                        "created_at": "2026-12-27T10:00:30Z",
                        "content": '{"session_id": "mcp12345", "status": "completed", "answer": "LGTM"}',
                    },
                    {
                        "step_index": 3,
                        "source": "MODEL",
                        "type": "GENERIC",
                        "status": "DONE",
                        "exit_code": 0,
                        "created_at": "2026-12-27T10:01:00Z",
                        "content": f"agent: worker1\nkind: pi\nterminal: t1\nsession: {pi_herdr_uuid}\n",
                    },
                    {
                        "step_index": 4,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "created_at": "2026-12-27T10:01:05Z",
                        "model": "gemini-4-neon-high",
                        "input_tokens": 1200,
                        "output_tokens": 80,
                        "tool_calls": [
                            {
                                "name": "run_command",
                                "args": {"CommandLine": "\"forge-agent-prompt worker1 'implement login handler'\""},
                            },
                            {
                                "name": "call_mcp_tool",
                                "args": {
                                    "ServerName": '"pi"',
                                    "ToolName": '"pi_close"',
                                    "Arguments": '{"session_id":"mcp12345"}',
                                },
                            },
                        ],
                    },
                    {
                        "step_index": 5,
                        "source": "MODEL",
                        "type": "GENERIC",
                        "status": "DONE",
                        "exit_code": 0,
                        "created_at": "2026-12-27T10:01:10Z",
                        "content": "verdict: settled",
                    },
                    {
                        "step_index": 6,
                        "source": "MODEL",
                        "type": "GENERIC",
                        "status": "DONE",
                        "created_at": "2026-12-27T10:01:12Z",
                        "content": json.dumps({"session_id": "mcp12345", "status": "closed", "session_file": str(pi_mcp_file)}),
                    },
                ],
            )

            # Pi session spawned via MCP
            _write_jsonl(
                pi_mcp_file,
                [
                    {"type": "session", "version": 3, "id": pi_mcp_uuid, "timestamp": "2026-12-27T10:00:10Z", "cwd": ws_path},
                    {"type": "session_info", "id": "i1", "parentId": None, "timestamp": "2026-12-27T10:00:10Z", "name": "astra-rev"},
                    {
                        "type": "message",
                        "id": "m1",
                        "parentId": "i1",
                        "timestamp": "2026-12-27T10:00:11Z",
                        "message": {"role": "user", "content": [{"type": "text", "text": "Review auth"}]},
                    },
                ],
            )

            # Pi session spawned via Herdr with BOTH driver prompt and human step-in!
            _write_jsonl(
                pi_herdr_file,
                [
                    {"type": "session", "version": 3, "id": pi_herdr_uuid, "timestamp": "2026-12-27T10:01:00Z", "cwd": ws_path},
                    {
                        "type": "message",
                        "id": "h1",
                        "parentId": None,
                        "timestamp": "2026-12-27T10:01:06Z",
                        "message": {"role": "user", "content": [{"type": "text", "text": "implement login handler"}]},
                    },
                    {
                        "type": "message",
                        "id": "h2",
                        "parentId": "h1",
                        "timestamp": "2026-12-27T10:02:00Z",
                        "message": {"role": "user", "content": [{"type": "text", "text": "Wait, keep legacy cookie name"}]},
                    },
                ],
            )

            # Direct human Pi session with repeated template prompt
            _write_jsonl(
                pi_human_file,
                [
                    {"type": "session", "version": 3, "id": pi_human_uuid, "timestamp": "2026-12-27T10:05:00Z", "cwd": ws_path},
                    {
                        "type": "message",
                        "id": "u1",
                        "parentId": None,
                        "timestamp": "2026-12-27T10:05:01Z",
                        "message": {"role": "user", "content": [{"type": "text", "text": "/forge drive build auth"}]},
                    },
                ],
            )

            sync_res = run_sync(
                db_dir=db_dir,
                since="all",
                roots={"agy": agy_root, "pi": pi_root},
            )
            self.assertGreaterEqual(sync_res["links"]["links_upserted"], 3)

            conn = open_sessions_db(db_dir, attach_retro=True)
            try:
                # 1. Verify MCP Pi session prompt attributed to 'session' (NOT human!)
                mcp_attr = conn.execute(
                    "SELECT sender_kind, attribution_channel FROM v_human_prompts WHERE session_uid = ?",
                    (f"pi:local:{pi_mcp_uuid}",),
                ).fetchone()
                self.assertEqual(mcp_attr["sender_kind"], "session")
                self.assertEqual(mcp_attr["attribution_channel"], "mcp.pi")

                # 2. Verify Herdr mixed pane: turn 0 = session (herdr), turn 1 = human step-in!
                herdr_attrs = conn.execute(
                    "SELECT turn_index, sender_kind, attribution_method FROM v_human_prompts WHERE session_uid = ? ORDER BY turn_index",
                    (f"pi:local:{pi_herdr_uuid}",),
                ).fetchall()
                self.assertEqual(len(herdr_attrs), 2)
                self.assertEqual(herdr_attrs[0]["sender_kind"], "session")
                self.assertEqual(herdr_attrs[1]["sender_kind"], "human")
                self.assertEqual(herdr_attrs[1]["attribution_method"], "herdr_human_step_in")

                # 3. Verify delegation graph connects AGY driver to both Pi sessions
                graph = query_graph(conn, agy_driver[:8])
                self.assertEqual(graph["node_count"], 3)
                channels = {e["channel"] for e in graph["edges"]}
                self.assertEqual(channels, {"mcp.pi", "herdr"})

                # 4. Verify prompts query groups repeated human prompt across AGY + Pi
                prompts = query_prompts(conn, sender="human", group_repeats=True)
                self.assertEqual(len(prompts["exact_repeats"]), 1)
                self.assertEqual(prompts["exact_repeats"][0]["count"], 2)

                # 5. Verify summary, tools, friction, drill, search, sql
                summary = query_summary(conn)
                self.assertEqual(summary["totals"]["sessions"], 4)
                tools = query_tools(conn)
                self.assertGreater(len(tools["by_tool"]), 0)
                _ = query_friction(conn)
                drill = query_drill(conn, agy_driver[:8])
                self.assertGreater(drill["trace_count"], 0)
                raw = query_drill(conn, agy_driver[:8], raw_line=0)
                self.assertIn("USER_REQUEST", raw["raw"])
                hits = query_search(conn, "cookie", scope="user")
                self.assertEqual(len(hits), 1)
                sql_res = query_sql(conn, "SELECT COUNT(*) AS n FROM sessions")
                self.assertEqual(sql_res["rows"][0]["n"], 4)

                # 6. Verify retrospectives.db lifecycle
                run_id = start_run(conn, kind="retro", model="gemini-neon")
                add_annotation(conn, target_kind="session", target_uid=f"agy:local:{agy_driver}", facet="outcome", value="success", run_id=run_id)
                upsert_pattern(conn, key="repeat-drive", title="Repeated drive", description="Desc", category="prompt_repetition")
                link_pattern_occurrence(conn, pattern_key="repeat-drive", target_kind="session", target_uid=f"agy:local:{agy_driver}", run_id=run_id, quote="/forge drive build auth")
                finish_run(conn, run_id, summary_md="Done")
                pats = list_patterns(conn)
                self.assertEqual(len(pats), 1)
                self.assertEqual(pats[0]["occurrence_count"], 1)
            finally:
                conn.close()

            # 7. Verify executable CLI entrypoint works end-to-end
            proc = subprocess.run(
                [sys.executable, str(_CLI), "--db-dir", str(db_dir), "summary", "--since", "all"],
                capture_output=True,
                text=True,
                check=True,
            )
            parsed = json.loads(proc.stdout)
            self.assertEqual(parsed["totals"]["sessions"], 4)


if __name__ == "__main__":
    unittest.main()
