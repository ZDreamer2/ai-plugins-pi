"""Fixture-based unit tests for the Antigravity CLI adapter."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ai_sessions.adapters import SyncOptions
from ai_sessions.adapters._agy import AgyAdapter
from ai_sessions.db import open_sessions_db


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


class AgyAdapterTests(unittest.TestCase):
    def test_sync_transcript_summaries_history_and_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agy"
            db_dir = Path(tmp) / "db"
            conv_id = "11111111-1111-1111-1111-111111111111"
            child_id = "22222222-2222-2222-2222-222222222222"
            herdr_child = "33333333-3333-3333-3333-333333333333"

            # Create conversation_summaries.db
            root.mkdir(parents=True)
            sconn = sqlite3.connect(str(root / "conversation_summaries.db"))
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
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, '', '', 0, 0, 0, 0, '2026-12-27T10:00:00Z')",
                (conv_id, "Build ai-sessions", '["file:///home/u/bico2/newbicotender.ru"]', "IDLE"),
            )
            sconn.commit()
            sconn.close()

            # Create history.jsonl
            _write_jsonl(
                root / "history.jsonl",
                [
                    {
                        "display": "/forge drive build schema",
                        "timestamp": 1798365600000,
                        "workspace": "/home/u/bico2/newbicotender.ru",
                        "conversationId": conv_id,
                        "type": "slash_command",
                    }
                ],
            )

            # Create transcript.jsonl
            tpath = root / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
            records = [
                {
                    "step_index": 0,
                    "source": "USER_EXPLICIT",
                    "type": "USER_INPUT",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:00Z",
                    "content": "<USER_REQUEST>\n/forge drive build schema\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nnow\n</ADDITIONAL_METADATA>",
                },
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:02Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 2000,
                    "cache_read_tokens": 500,
                    "output_tokens": 120,
                    "thinking": "Let us plan carefully.",
                    "tool_calls": [
                        {
                            "name": "read_file",
                            "args": {"Path": '"/home/u/bico2/newbicotender.ru/.agents/skills/forge/SKILL.md"'},
                        },
                        {
                            "name": "run_command",
                            "args": {
                                "CommandLine": '"forge-agent-start builder pi --token supersecret999"'
                            },
                        },
                        {
                            "name": "invoke_subagent",
                            "args": {"Role": '"Reviewer"', "TypeName": '"self"', "Prompt": '"Check it"'},
                        },
                        {
                            "name": "call_mcp_tool",
                            "args": {
                                "ServerName": '"pi"',
                                "ToolName": '"pi_spawn"',
                                "Arguments": '{"cwd":"/home/u/bico2/newbicotender.ru","name":"astra-rev","message":"Review"}',
                            },
                        },
                    ],
                },
                {
                    "step_index": 2,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:03Z",
                    "content": "Created At: 2026-12-27T13:00:03+03:00\nCompleted At: 2026-12-27T13:00:04+03:00\n# Forge",
                },
                {
                    "step_index": 3,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "exit_code": 0,
                    "created_at": "2026-12-27T10:00:05Z",
                    "content": f"Created At: 2026-12-27T13:00:05+03:00\nCompleted At: 2026-12-27T13:00:08+03:00\nagent: builder\nkind: pi\nterminal: t12\nsession: {herdr_child}\n",
                },
                {
                    "step_index": 4,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:09Z",
                    "content": f'Created At: 2026-12-27T13:00:09+03:00\nCompleted At: 2026-12-27T13:00:10+03:00\n{{"conversationId": "{child_id}"}}',
                },
                {
                    "step_index": 5,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:11Z",
                    "content": '{"session_id": "abcd1234", "status": "completed", "answer": "Looks good"}',
                },
                {
                    "step_index": 6,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:12Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 3000,
                    "output_tokens": 80,
                    "content": "All done with review.",
                    "tool_calls": [
                        {
                            "name": "call_mcp_tool",
                            "args": {
                                "ServerName": '"pi"',
                                "ToolName": '"pi_close"',
                                "Arguments": '{"session_id":"abcd1234"}',
                            },
                        },
                        {
                            "name": "run_command",
                            "args": {"CommandLine": '"git status --badflag"'},
                        },
                    ],
                },
                {
                    "step_index": 7,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": "2026-12-27T10:00:13Z",
                    "content": '{"session_id": "abcd1234", "status": "closed", "session_file": "/home/u/.pi/agent/sessions/ws/2026-12-27_44444444-4444-4444-4444-444444444444.jsonl"}',
                },
                {
                    "step_index": 8,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "ERROR",
                    "exit_code": 129,
                    "created_at": "2026-12-27T10:00:14Z",
                    "content": "error: unknown option `badflag'",
                },
            ]
            _write_jsonl(tpath, records)

            conn = open_sessions_db(db_dir)
            try:
                adapter = AgyAdapter()
                stats = adapter.sync(conn, SyncOptions(roots={"agy": root}))
                self.assertEqual(stats.files_synced, 1)
                self.assertEqual(stats.events_inserted, 9)

                # Verify session & workspace
                srow = conn.execute("SELECT title, cwd FROM sessions WHERE native_id = ?", (conv_id,)).fetchone()
                self.assertEqual(srow["title"], "Build ai-sessions")
                self.assertEqual(srow["cwd"], "/home/u/bico2/newbicotender.ru")

                # Verify prompt cleaning, slash command, and skill_read
                pt = conn.execute("SELECT clean_text FROM prompt_texts").fetchone()
                self.assertEqual(pt["clean_text"], "/forge drive build schema")
                skills = {
                    (r["kind"], r["name"], r["subcommand"])
                    for r in conn.execute("SELECT kind, name, subcommand FROM skill_invocations").fetchall()
                }
                self.assertIn(("slash_command", "forge", "drive build"), skills)
                self.assertIn(("skill_read", "forge", None), skills)

                # Verify secret redaction in shell_commands
                cmds = [r["command"] for r in conn.execute("SELECT command FROM shell_commands").fetchall()]
                self.assertTrue(any("[REDACTED]" in c for c in cmds))
                self.assertFalse(any("supersecret999" in c for c in cmds))

                # Verify error capture & error_fts
                errs = conn.execute("SELECT exit_code, error_text FROM v_tool_errors").fetchall()
                self.assertEqual(len(errs), 1)
                self.assertEqual(errs[0]["exit_code"], 129)
                ehit = conn.execute("SELECT rowid FROM error_fts WHERE error_fts MATCH 'badflag'").fetchone()
                self.assertIsNotNone(ehit)

                # Verify link observations captured all 3 channels
                obs = {
                    (r["channel"], r["obs_kind"], r["target_native_id"], r["alias"])
                    for r in conn.execute(
                        "SELECT channel, obs_kind, target_native_id, alias FROM link_observations"
                    ).fetchall()
                }
                self.assertIn(("agy.native", "spawn_receipt", child_id, None), obs)
                self.assertIn(("herdr", "spawn_receipt", herdr_child, "builder"), obs)
                self.assertIn(("mcp.pi", "mcp_spawn", None, "abcd1234"), obs)
                self.assertIn(("mcp.pi", "mcp_session_file", None, "abcd1234"), obs)

                # Verify human_history ingested
                hcnt = conn.execute("SELECT COUNT(*) FROM human_history").fetchone()[0]
                self.assertEqual(hcnt, 1)

                # Re-sync unchanged -> skipped
                stats2 = adapter.sync(conn, SyncOptions(roots={"agy": root}))
                self.assertEqual(stats2.files_skipped, 1)
                self.assertEqual(stats2.files_synced, 0)

                # Incremental append -> adds 1 event without duplicating old ones
                with tpath.open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {
                                "step_index": 9,
                                "source": "USER_EXPLICIT",
                                "type": "USER_INPUT",
                                "status": "DONE",
                                "created_at": "2026-12-27T10:01:00Z",
                                "content": "<USER_REQUEST>\nFollow-up check\n</USER_REQUEST>",
                            }
                        )
                        + "\n"
                    )
                stats3 = adapter.sync(conn, SyncOptions(roots={"agy": root}))
                self.assertEqual(stats3.files_synced, 1)
                self.assertEqual(stats3.events_inserted, 1)
                total_ev = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
                self.assertEqual(total_ev, 10)

                # Duplicate step_index on subsequent line must not trigger UNIQUE violation
                with tpath.open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {
                                "step_index": 9,
                                "source": "MODEL",
                                "type": "GENERIC",
                                "status": "DONE",
                                "created_at": "2026-12-27T10:01:02Z",
                                "content": "OK",
                            }
                        )
                        + "\n"
                    )
                stats4 = adapter.sync(conn, SyncOptions(roots={"agy": root}))
                self.assertEqual(stats4.warnings, [])
                self.assertEqual(stats4.events_inserted, 1)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
