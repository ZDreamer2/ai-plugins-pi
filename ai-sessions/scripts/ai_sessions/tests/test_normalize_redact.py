"""Unit tests for prompt/workspace/tool/shell normalization and secret redaction."""

from __future__ import annotations

import unittest

from ai_sessions import (
    REDACTED,
    classify_tool,
    make_relative_path,
    normalize_prompt,
    normalize_workspace,
    parse_shell_command,
    parse_since_spec,
    parse_slash_command,
    parse_timestamp_ms,
    redact_text,
)


class NormalizeRedactTests(unittest.TestCase):
    def test_redact_secrets(self) -> None:
        cmd = (
            'curl -H "Authorization: Bearer secret_tok_123456789" '
            '-H "x-antigravity-csrf-token: abcdef123456" '
            'https://user:superpass@example.com/api '
            'API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz1234 --token mysecrettoken99'
        )
        redacted = redact_text(cmd)
        assert redacted is not None
        self.assertNotIn("secret_tok_123456789", redacted)
        self.assertNotIn("abcdef123456", redacted)
        self.assertNotIn("superpass", redacted)
        self.assertNotIn("sk-proj-abcdefgh", redacted)
        self.assertNotIn("mysecrettoken99", redacted)
        self.assertIn(REDACTED, redacted)
        self.assertIn("https://user:[REDACTED]@example.com/api", redacted)

    def test_clean_agy_prompt(self) -> None:
        raw = (
            "<USER_REQUEST>\n/forge chunk plan /home/zdreamer/bico/newbicotender.ru/plans/30740-Foo/IssueSpec.md\n"
            "</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: 2026-12-27T03:38:28+03:00.\n</ADDITIONAL_METADATA>"
        )
        norm = normalize_prompt(raw, harness="agy")
        self.assertEqual(norm.extraction_method, "agy_user_request")
        self.assertEqual(
            norm.clean_text,
            "/forge chunk plan /home/zdreamer/bico/newbicotender.ru/plans/30740-Foo/IssueSpec.md",
        )
        self.assertGreater(norm.removed_chars, 40)
        self.assertEqual(norm.template_text, "/forge chunk plan <PATH>")
        slash = parse_slash_command(norm.clean_text)
        self.assertIsNotNone(slash)
        assert slash is not None
        self.assertEqual(slash[0], "forge")
        self.assertEqual(slash[1], "chunk plan")

    def test_clean_pi_skill_prompt(self) -> None:
        raw = (
            '<skill name="forge" location="/home/u/repo/.pi/skills/forge/SKILL.md">\n'
            "Huge 8KB skill body...\n</skill>\n\n"
            "drive build issue #30954"
        )
        norm = normalize_prompt(raw, harness="pi")
        self.assertEqual(norm.extraction_method, "pi_skill_strip")
        self.assertEqual(norm.clean_text, "drive build issue #30954")
        self.assertEqual(len(norm.extracted_skills), 1)
        self.assertEqual(norm.extracted_skills[0].name, "forge")
        self.assertEqual(norm.template_text, "drive build issue <NUM>")

    def test_workspace_and_relative_path(self) -> None:
        root, proj, label = normalize_workspace("file:///home/zdreamer/bico2/newbicotender.ru")
        self.assertEqual(root, "/home/zdreamer/bico2/newbicotender.ru")
        self.assertEqual(proj, "newbicotender.ru")
        self.assertEqual(label, "bico2")
        absp, relp = make_relative_path("/home/zdreamer/bico2/newbicotender.ru/ai/zd-plugins/README.md", root)
        self.assertEqual(absp, "/home/zdreamer/bico2/newbicotender.ru/ai/zd-plugins/README.md")
        self.assertEqual(relp, "ai/zd-plugins/README.md")

    def test_classify_tool_and_shell(self) -> None:
        self.assertEqual(
            classify_tool("agy", "call_mcp_tool", {"ServerName": '"pi"', "ToolName": '"pi_spawn"'}),
            ("pi", "pi_spawn", "agent.spawn"),
        )
        self.assertEqual(classify_tool("pi", "bash"), (None, "shell", "shell.execute"))
        sh = parse_shell_command('FOO=1 "/home/zdreamer/bico2/newbicotender.ru/.agents/bin/forge-agent-start" worker agv_neon')
        self.assertEqual(sh.executable, "forge-agent-start")
        self.assertEqual(sh.command_head, "forge-agent-start")

        sh2 = parse_shell_command("git -C /home/zdreamer/bico/newbicotender.ru status -sb && echo ok")
        self.assertEqual(sh2.executable, "git")
        self.assertEqual(sh2.command_head, "git status")

    def test_timestamps_and_since(self) -> None:
        ms, tz = parse_timestamp_ms("2026-12-27T18:08:10+03:00")
        self.assertIsNotNone(ms)
        self.assertEqual(tz, 180)
        since = parse_since_spec("7d", ref_ms=10_000_000_000)
        self.assertEqual(since, 10_000_000_000 - 7 * 86400 * 1000)


if __name__ == "__main__":
    unittest.main()
