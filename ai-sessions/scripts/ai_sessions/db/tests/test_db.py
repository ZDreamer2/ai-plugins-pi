"""Unit tests for ai_sessions.db schema, upserts, ATTACH, and FTS5."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ai_sessions.db import (
    RETRO_SCHEMA_VERSION,
    SESSIONS_SCHEMA_VERSION,
    make_event_uid,
    open_retro_db,
    open_sessions_db,
    rebuild_fts,
    upsert_command_fts,
    upsert_error_fts,
    upsert_message_fts,
    upsert_session,
    upsert_workspace,
)


class DbTests(unittest.TestCase):
    def test_schema_attach_and_rebuild_preserves_retro(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp)
            conn = open_sessions_db(db_dir, attach_retro=True)
            try:
                self.assertEqual(
                    conn.execute("PRAGMA user_version").fetchone()[0],
                    SESSIONS_SCHEMA_VERSION,
                )
                self.assertEqual(
                    conn.execute("SELECT value FROM retro.meta WHERE key = 'schema_version'").fetchone()[0],
                    str(RETRO_SCHEMA_VERSION),
                )
                conn.execute(
                    "INSERT INTO retro.patterns(key, title, description, category, created_at, updated_at) "
                    "VALUES ('p1', 'Test', 'Desc', 'prompt_repetition', 1000, 1000)"
                )
                conn.commit()
            finally:
                conn.close()

            # Rebuild sessions.db — retrospectives.db MUST survive untouched
            conn2 = open_sessions_db(db_dir, attach_retro=True, rebuild=True)
            try:
                row = conn2.execute("SELECT key, title FROM retro.patterns WHERE key = 'p1'").fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["title"], "Test")
            finally:
                conn2.close()

            retro_only = open_retro_db(db_dir, readonly=True)
            try:
                self.assertEqual(
                    retro_only.execute("PRAGMA user_version").fetchone()[0],
                    RETRO_SCHEMA_VERSION,
                )
            finally:
                retro_only.close()

    def test_stub_enrichment_upsert_and_fts_views(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = open_sessions_db(tmp)
            try:
                ws_id = upsert_workspace(conn, "/home/u/bico2/newbicotender.ru", "newbicotender.ru", "bico2")
                # Create stub first
                sid1, uid1 = upsert_session(conn, harness="pi", native_id="abc", is_stub=1)
                self.assertEqual(uid1, "pi:local:abc")
                # Enrich stub with real session data — must keep same row id and clear is_stub
                sid2, uid2 = upsert_session(
                    conn,
                    harness="pi",
                    native_id="abc",
                    workspace_id=ws_id,
                    cwd="/home/u/bico2/newbicotender.ru",
                    title="Plan review",
                    started_at=1000,
                    last_event_at=5000,
                    is_stub=0,
                )
                self.assertEqual(sid1, sid2)
                self.assertEqual(uid1, uid2)
                srow = conn.execute("SELECT is_stub, title, cwd FROM sessions WHERE id = ?", (sid1,)).fetchone()
                self.assertEqual(srow["is_stub"], 0)
                self.assertEqual(srow["title"], "Plan review")

                euid = make_event_uid(uid1, "step:0")
                cur = conn.execute(
                    "INSERT INTO events(uid, session_id, seq, native_id, kind, occurred_at) VALUES (?, ?, 0, 'step:0', 'message', 1000)",
                    (euid, sid1),
                )
                eid = cur.lastrowid
                mcur = conn.execute(
                    "INSERT INTO messages(event_id, session_id, ordinal, role, body, body_chars) VALUES (?, ?, 0, 'user', 'проверка поиска', 15)",
                    (eid, sid1),
                )
                mid = mcur.lastrowid
                assert mid is not None
                conn.execute(
                    "INSERT INTO prompt_texts(message_id, clean_text, normalized_text, normalized_hash, template_text, template_hash, removed_chars, extraction_method, normalizer_version) "
                    "VALUES (?, 'проверка поиска', 'проверка поиска', 'h1', 'проверка поиска', 't1', 0, 'raw', '1')",
                    (mid,),
                )
                conn.execute(
                    "INSERT INTO prompt_attributions(message_id, sender_kind, channel, method, confidence, status) "
                    "VALUES (?, 'human', 'cli', 'test', 1.0, 'accepted')",
                    (mid,),
                )
                upsert_message_fts(conn, mid, user_body="проверка поиска")
                conn.commit()

                # Verify FTS5 unicode61 search works for Russian + prefix
                hit = conn.execute(
                    "SELECT rowid FROM message_fts WHERE message_fts MATCH 'user_body:провер*'"
                ).fetchone()
                self.assertIsNotNone(hit)
                self.assertEqual(hit[0], mid)

                # Verify rebuild_fts works
                rebuild_fts(conn)
                hit2 = conn.execute(
                    "SELECT rowid FROM message_fts WHERE message_fts MATCH 'user_body:поиска'"
                ).fetchone()
                self.assertIsNotNone(hit2)

                # Verify views return clean summary & human prompt
                summary = conn.execute("SELECT * FROM v_sessions_summary WHERE uid = ?", (uid1,)).fetchone()
                self.assertEqual(summary["initiator"], "human")
                self.assertEqual(summary["duration_ms"], 4000)
                self.assertEqual(summary["user_messages"], 1)

                hp = conn.execute("SELECT turn_index, clean_text FROM v_human_prompts WHERE session_uid = ?", (uid1,)).fetchone()
                self.assertEqual(hp["turn_index"], 0)
                self.assertEqual(hp["clean_text"], "проверка поиска")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
