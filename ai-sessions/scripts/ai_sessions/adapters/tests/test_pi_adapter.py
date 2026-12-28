"""Exercise Pi ingestion against temporary JSONL trees and real SQLite indexes."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ai_sessions.adapters import SyncOptions, SyncStats
from ai_sessions.adapters._pi import PiAdapter
from ai_sessions.db import open_sessions_db

_PARENT = "0093b8ff-a121-405e-a72c-3035b4b8cb6a"
_CHILD = "592d6b3b-bdf6-44d1-bda5-55ab96b382ca"
_HEADER = {
    "type": "session", "version": 3, "id": _PARENT,
    "timestamp": "2026-01-01T03:00:00+03:00", "cwd": "/home/u/bico/project",
}


def _line(record: dict[str, Any]) -> bytes:
    return (json.dumps(record, ensure_ascii=False) + "\n").encode()


def _message(entry_id: str, role: str, content: Any, parent: str | None = None, **fields: Any) -> dict:
    return {
        "type": "message", "id": entry_id, "parentId": parent, "timestamp": "2026-01-01T00:01:00Z",
        "message": {"role": role, "content": content, **fields},
    }


def _call(call_id: str, name: str, **args: Any) -> dict:
    return {"type": "toolCall", "id": call_id, "name": name, "arguments": args}


class PiAdapterTest(unittest.TestCase):
    """Verify projections, incremental checkpoints and cross-session evidence."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "sessions"
        self.path = self.root / "--home-u-bico-project--" / f"2026-01-01_{_PARENT}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.db = open_sessions_db(Path(temp.name) / "db")
        self.addCleanup(self.db.close)

    def sync(self, **options: Any) -> SyncStats:
        stats = PiAdapter().sync(self.db, SyncOptions(roots={"pi": self.root}, **options))
        self.assertEqual(stats.warnings, [])
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        return stats

    def one(self, sql: str) -> sqlite3.Row:
        rows = self.db.execute(sql).fetchall()
        self.assertEqual(len(rows), 1, sql)
        return rows[0]

    def test_branching_messages_tools_usage_and_search(self) -> None:
        tag = '<skill name="forge" location="/skills/forge/SKILL.md">boilerplate</skill>'
        prompt = "/forge drive build\nПривет"
        failure = "ошибка badflag PASSWORD=supersecret99 " + "x" * 1200
        entries = [
            _HEADER,
            {"type": "model_change", "id": "m", "provider": "vendor", "modelId": "test"},
            {"type": "thinking_level_change", "id": "t", "parentId": "m", "thinkingLevel": "high"},
            _message("s", "system", "hiddeninstructions", "t"),
            _message("u", "user", [{"type": "text", "text": tag}, {"type": "text", "text": prompt}], "s"),
            _message("a", "assistant", [
                {"type": "thinking", "thinking": "hiddenreasoning"},
                {"type": "text", "text": "Visibleanswer"},
                _call("c1", "read", path="skills/forge/SKILL.md", offset=2, limit=3),
                _call("c2", "edit", path="/home/u/bico/project/code.py"),
                _call("c3", "write", path="file.txt", content="TOKEN=supersecret99"),
                _call("c4", "bash", command="deploytool --token supersecret99", env={"apiKey": "supersecret99"}),
            ], "u", model="test", provider="vendor", thinkingLevel="high", stopReason="toolUse",
                durationMs=230, usage={"input": 5, "output": 7, "cacheRead": 9, "cacheWrite": 0,
                                       "reasoning": 3, "totalTokens": 21, "cost": {"total": 0.0123457}}),
            _message("r", "toolResult", [{"type": "text", "text": failure}], "a",
                     toolCallId="c4", toolName="bash", isError=True, durationMs=42),
            _message("b", "user", "STEERING: another branch", "u"),
            _message("b2", "assistant", "No cost", "b", usage={"input": 0}),
            {"type": "compaction", "id": "comp"},
            {"type": "branch_summary", "id": "summary"},
            {"type": "custom_message", "id": "custom", "customType": "notice"},
            {"type": "session_info", "id": "info", "name": "Session title"},
        ]
        data = b"".join(map(_line, entries))
        self.path.write_bytes(data)
        stats = self.sync()
        self.assertEqual((stats.files_synced, stats.sessions_upserted, stats.events_inserted), (1, 1, len(entries)))
        summary = self.one("SELECT * FROM v_sessions_summary")
        self.assertEqual(summary["uid"], f"pi:local:{_PARENT}")
        self.assertEqual((summary["title"], summary["project_key"], summary["cwd"]),
                         ("Session title", "project", _HEADER["cwd"]))
        self.assertEqual((summary["started_at"], summary["last_event_at"]), (1767225600000, 1767225660000))
        events = self.db.execute("SELECT * FROM events ORDER BY seq").fetchall()
        self.assertEqual(events[0]["tz_offset_min"], 180)
        self.assertEqual(events[0]["kind"], "session_start")
        self.assertEqual(events[6]["kind"], "tool_result")
        self.assertEqual(events[5]["parent_event_id"], events[4]["id"])
        self.assertEqual(events[7]["parent_event_id"], events[4]["id"])
        for seq, row in enumerate(events):
            self.assertEqual((row["seq"], row["line_no"]), (seq, seq + 1))
            start = row["byte_offset"]
            self.assertEqual(data[start:start + row["byte_length"]], _line(entries[seq]))
            if seq not in (0, 6):
                self.assertEqual(row["kind"], entries[seq]["type"])

        system = self.one("SELECT body, body_chars FROM messages WHERE role='system'")
        self.assertEqual(tuple(system), (None, len("hiddeninstructions")))
        user = self.one("""SELECT * FROM messages m JOIN prompt_texts p ON p.message_id=m.id
                           WHERE p.extraction_method='pi_skill_strip'""")
        self.assertEqual((user["body"], user["clean_text"], user["removed_chars"]), (prompt, prompt, len(tag) + 1))
        steering = self.one("SELECT metadata_json FROM messages WHERE body LIKE 'STEERING:%'")
        self.assertIs(json.loads(steering[0])["steering"], True)
        agent = self.one("SELECT * FROM messages WHERE role='assistant' AND model='test'")
        self.assertEqual((agent["body"], agent["thinking_present"], agent["thinking_chars"]),
                         ("Visibleanswer", 1, len("hiddenreasoning")))
        skills = self.db.execute("SELECT kind, name, subcommand, source_path FROM skill_invocations ORDER BY id")
        self.assertEqual([tuple(r) for r in skills], [
            ("skill", "forge", None, "/skills/forge/SKILL.md"),
            ("slash_command", "forge", "drive build", None),
            ("skill_read", "forge", None, "skills/forge/SKILL.md"),
        ])
        paths = self.db.execute("SELECT operation, relative_path FROM file_accesses ORDER BY id")
        self.assertEqual([tuple(r) for r in paths], [("read", "skills/forge/SKILL.md"),
                                                     ("edit", "code.py"), ("write", "file.txt")])
        usage = self.one("SELECT * FROM model_usage WHERE model='test'")
        self.assertEqual((usage["usage_semantics"], usage["reported_cost_micros"], usage["duration_ms"]),
                         ("pi_usage_v1", 12346, 230))
        self.assertEqual(tuple(usage[k + "_tokens"] for k in ("input", "output", "cache_read", "cache_write",
                                                             "reasoning", "total")), (5, 7, 9, 0, 3, 21))
        missing = self.one("SELECT reported_cost_micros, input_tokens, output_tokens FROM model_usage WHERE model IS NULL")
        self.assertEqual(tuple(missing), (None, 0, None))
        call = self.one("SELECT * FROM tool_calls WHERE native_call_id='c4'")
        self.assertEqual((call["uid"], call["capability"]), (f"pi:local:{_PARENT}#e:a#tc:3", "shell.execute"))
        result = self.one("SELECT * FROM tool_results")
        self.assertEqual((result["tool_call_id"], result["match_method"], result["is_error"]),
                         (call["id"], "native_call_id", 1))
        self.assertEqual((result["duration_ms"], result["output_bytes"]), (42, len(failure.encode())))
        self.assertEqual((len(result["summary"]), len(result["error_text"])), (512, 1024))
        self.assertIn("[REDACTED]", result["summary"])
        self.assertIn("[REDACTED]", json.loads(call["args_json"])["command"])
        self.assertNotIn("supersecret99", "\n".join(self.db.iterdump()))
        self.assertEqual(self.one("SELECT rowid FROM message_fts WHERE user_body MATCH 'привет'")[0], user["id"])
        self.assertEqual(self.one("SELECT rowid FROM message_fts WHERE agent_body MATCH 'visibleanswer'")[0], agent["id"])
        self.assertEqual(self.one("""SELECT count(*) FROM message_fts WHERE message_fts MATCH
                                  'hiddeninstructions OR hiddenreasoning OR boilerplate'""")[0], 0)
        self.one("SELECT rowid FROM command_fts WHERE command_fts MATCH 'deploytool'")
        self.assertEqual(self.one("SELECT rowid FROM error_fts WHERE error_fts MATCH 'badflag'")[0], result["id"])

    def test_incremental_append_partial_line_and_driver_receipts(self) -> None:
        calls = _message("a", "assistant", [
            _call("start", "bash", command="forge-agent-start worker agv"),
            _call("send", "bash", command="forge-agent-prompt worker 'review this'"),
            _call("remote", "bash", command="bico-ai-agent-launch --project crm"),
        ])
        initial = _line(_HEADER) + _line(calls)
        receipt = _line(_message("r", "toolResult", f"agent: worker\nkind: agv\nterminal: pane1\nsession: {_CHILD}",
                                 "a", toolCallId="start", isError=False))
        self.path.write_bytes(initial + receipt[:25])
        self.assertEqual(self.sync().events_inserted, 2)
        source = self.one("SELECT * FROM sources")
        self.assertEqual((source["committed_line"], source["committed_offset"]), (2, len(initial)))
        self.assertEqual(source["size_bytes"], len(initial) + 25)
        self.assertTrue(source["checkpoint_hash"])
        self.assertEqual(self.sync().files_skipped, 1)
        with self.path.open("ab") as stream:
            stream.write(receipt[25:])
            stream.write(_line(_message("remote-result", "toolResult", "sessionId: 4217", "a", toolCallId="remote")))
            stream.write(_line(_message("orphan", "toolResult", "ok", "a", toolCallId="missing")))
            stream.write(_line({"type": "session_info", "id": "info", "name": "Renamed"}))
        self.assertEqual(self.sync().events_inserted, 4)
        self.assertEqual(self.one("SELECT title FROM sessions")[0], "Renamed")
        child = self.one("SELECT * FROM events WHERE native_id='r'")
        self.assertEqual((child["seq"], child["line_no"], child["byte_offset"]), (2, 3, len(initial)))
        self.assertEqual(child["parent_event_id"], self.one("SELECT id FROM events WHERE native_id='a'")[0])
        orphan = self.one("SELECT tool_call_id, match_method, is_error FROM tool_results WHERE native_call_id='missing'")
        self.assertEqual(tuple(orphan), (None, "unmatched", None))
        obs = self.db.execute("SELECT channel, obs_kind, target_harness, target_native_id, alias FROM link_observations")
        self.assertEqual({tuple(r) for r in obs}, {
            ("herdr", "spawn_receipt", "agy", _CHILD, "worker"),
            ("herdr", "prompt", None, None, "worker"),
            ("bico.remote", "spawn_receipt", "bico-agent", "4217", None),
        })
        payload = self.one("SELECT payload_json FROM link_observations WHERE obs_kind='prompt'")[0]
        self.assertEqual(json.loads(payload)["raw_args"], "'review this'")
        self.assertEqual(self.one("SELECT committed_offset FROM sources")[0], self.path.stat().st_size)

    def test_nested_child_before_parent_fork_and_broken_link(self) -> None:
        child = self.path.with_suffix("") / "worker" / "file.jsonl"
        child.parent.mkdir(parents=True)
        child.write_bytes(_line(dict(_HEADER, id=_CHILD, parentSessionPath=str(self.path))))
        broken = self.root / "broken.jsonl"
        broken.symlink_to(self.root / "missing.jsonl")
        stats = self.sync()
        self.assertEqual((stats.files_scanned, stats.files_broken, stats.files_synced), (2, 1, 1))
        self.assertEqual(self.one("SELECT path FROM sources WHERE status='broken_link'")[0], str(broken))
        parent = self.one("SELECT * FROM sessions WHERE is_stub=1")
        self.assertEqual(parent["native_id"], _PARENT)
        nested = self.one("SELECT * FROM link_observations WHERE obs_kind='nested_subagent'")
        self.assertEqual((nested["channel"], nested["target_harness"], nested["source_session_id"], nested["target_native_id"]),
                         ("pi.native", "pi", parent["id"], _CHILD))
        fork = self.one("SELECT * FROM link_observations WHERE obs_kind='parent_session_path'")
        self.assertEqual((fork["channel"], fork["target_path"]), ("pi.native", str(self.path)))
        self.assertEqual(fork["source_session_id"], self.one("SELECT id FROM sessions WHERE is_stub=0")[0])
        self.path.write_bytes(_line(_HEADER) + _line(_message("u", "user", "original")))
        self.assertEqual(self.sync().events_inserted, 2)
        self.assertEqual(self.one(f"SELECT is_stub FROM sessions WHERE id={parent['id']}")[0], 0)
        self.path.write_bytes(_line(_HEADER))
        self.sync()
        self.assertEqual(self.one("SELECT COUNT(*) FROM link_observations")[0], 2)
        child.write_bytes(_line(dict(_HEADER, id=_CHILD)))
        self.sync()
        self.assertEqual(self.one("SELECT obs_kind FROM link_observations")[0], "nested_subagent")

    def test_since_rebuild_rewrite_and_truncation_remove_stale_rows(self) -> None:
        records = [
            _HEADER, _message("u", "user", "oldword"),
            _message("a", "assistant", [_call("c", "bash", command="forge-agent-prompt worker stalecommand")]),
            _message("r", "toolResult", "staleerror", toolCallId="c", isError=True),
            {"type": "session_info", "id": "info", "name": "Old title"},
        ]
        original = b"".join(map(_line, records))
        self.path.write_bytes(original)
        since = self.path.stat().st_mtime_ns // 1_000_000 + 5000
        self.assertEqual(self.sync(since_ms=since).files_skipped, 1)
        self.assertEqual(self.sync(full_rebuild=True, since_ms=since).events_inserted, 5)
        self.assertEqual(self.sync(full_rebuild=True).events_inserted, 5)
        self.assertEqual(self.one("SELECT COUNT(*) FROM link_observations")[0], 1)
        stamp = self.path.stat().st_mtime_ns
        self.path.write_bytes(original.replace(b"oldword", b"newword"))
        os.utime(self.path, ns=(stamp, stamp))
        self.assertEqual(self.sync().events_inserted, 5)
        self.assertEqual(self.one("SELECT user_body FROM message_fts WHERE user_body MATCH 'newword'")[0], "newword")
        self.path.write_bytes(_line(_HEADER))
        self.assertEqual(self.sync().events_inserted, 1)
        for table in ("messages", "tool_calls", "tool_results", "message_fts", "command_fts", "error_fts", "link_observations"):
            self.assertEqual(self.one(f"SELECT COUNT(*) FROM {table}")[0], 0, table)
        self.assertIsNone(self.one("SELECT title FROM sessions")[0])

    def test_failed_rewrite_preserves_checkpoint_and_recovers(self) -> None:
        initial = _line(_HEADER) + _line(_message("u", "user", "original"))
        self.path.write_bytes(initial)
        self.sync()
        updated = _line(_HEADER) + _line(_message("u", "user", "revised"))
        self.path.write_bytes(updated + b"{invalid}\n")
        stats = PiAdapter().sync(self.db, SyncOptions(roots={"pi": self.root}))
        self.assertEqual((stats.events_inserted, len(stats.warnings)), (0, 1))
        self.assertEqual(tuple(self.one("SELECT status, committed_offset FROM sources")), ("error", len(initial)))
        self.assertEqual(self.one("SELECT user_body FROM message_fts")[0], "original")
        self.path.write_bytes(updated)
        self.assertEqual(self.sync().events_inserted, 2)
        self.assertEqual(tuple(self.one("SELECT status, error_text FROM sources")), ("ok", None))
        self.assertEqual(self.one("SELECT user_body FROM message_fts")[0], "revised")

    def test_incomplete_header_and_utf8_bounds(self) -> None:
        self.path.write_bytes(_line(_HEADER)[:-1])
        self.assertEqual(self.sync().events_inserted, 0)
        text = "界" * 30000
        with self.path.open("ab") as stream:
            stream.write(b"\n" + _line(_message("u", "user", text)))
        self.assertEqual(self.sync().events_inserted, 2)
        row = self.one("""SELECT body, body_chars, is_truncated, clean_text, user_body FROM messages m
                          JOIN prompt_texts p ON p.message_id=m.id JOIN message_fts f ON f.rowid=m.id""")
        self.assertEqual((row["body_chars"], row["is_truncated"]), (len(text), 1))
        self.assertEqual(row["body"], text[:65536 // 3])
        self.assertEqual(row["body"], row["clean_text"])
        self.assertEqual(row["body"], row["user_body"])

    def test_five_level_nested_subagent_and_skips_subagent_artifacts(self) -> None:
        deep_child = (
            self.root
            / "--home-dev-bico3-app--"
            / "2026-12-27T14-20-35-089Z_parent-deep-id"
            / "sub-uuid"
            / "run-0"
            / "session.jsonl"
        )
        deep_child.parent.mkdir(parents=True)
        deep_child.write_bytes(_line({**_HEADER, "id": "deep-child-id"}))

        artifact = self.root / "--home-dev-bico3-app--" / "subagent-artifacts" / "abc_default_0_transcript.jsonl"
        artifact.parent.mkdir(parents=True)
        artifact.write_bytes(b'{"not":"a-session"}\n')

        stats = self.sync()
        self.assertEqual(stats.warnings, [])
        self.assertEqual(stats.files_scanned, 1)
        obs = self.one(
            "SELECT s.native_id, lo.target_native_id FROM link_observations lo "
            "JOIN sessions s ON s.id = lo.source_session_id WHERE lo.obs_kind = 'nested_subagent'"
        )
        self.assertEqual(tuple(obs), ("parent-deep-id", "deep-child-id"))
