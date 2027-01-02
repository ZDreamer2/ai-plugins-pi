"""Exercise Pi Roam's rendering and host-specific preflight through the public API."""

from pathlib import Path
import tempfile
import unittest

from marketplace.build.rendering import preflight_pi, render_file, render_file_result
from marketplace.source import discover_source


class PiRoamTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        plugin = root / "demo"
        plugin.mkdir()
        (plugin / "ai-plugin.yml").write_text("name: demo\ndescription: Demo\n")
        (plugin / "bin").mkdir()
        (plugin / "bin/run").touch(mode=0o755)
        self.path = "demo/skills/check/SKILL.md"
        self.skill = root / self.path
        self.skill.parent.mkdir(parents=True)
        self.header = "---\nname: check\ndescription: Check\nmodel: sonnet\n---\n"
        self.skill.write_text(self.header + "Check.\n")
        self.inventory = discover_source(root)

    def test_native_placeholders(self) -> None:
        question = (
            "pi__things__workspace__ask (asynchronous: returns a receipt immediately, "
            "not an answer; asking never authorizes dependent actions — end your turn "
            "and wait for the reply)"
        )
        text = (
            "${AGENT_SKILL(demo:check)} ${AGENT_SUBAGENT_TOOL} ${AGENT_FORK}\n"
            "${AGENT_SUBAGENT_FOLLOWUP_TOOL} ${AGENT_QUESTION_TOOL} `${AGENT_QUESTION_TOOL}`"
        )
        self.assertEqual(render_file(text, "doc.md", "pi-roam", self.inventory), (
            '@demo-check pi__subagents__tools__spawn `pi__subagents__tools__spawn` with `context: "fork"` '
            "(a fork: it inherits the parent session's context)\n"
            f"pi__subagents__tools__send {question} `{question}`"
        ))
        with self.assertRaisesRegex(ValueError, "published Pi skill"):
            render_file("${AGENT_SKILL(missing)}", "doc.md", "pi-roam", self.inventory)
        with self.assertRaisesRegex(ValueError, "Unknown agent tree"):
            render_file(text, "doc.md", "unknown", self.inventory)

    def test_findings_use_reduced_frontmatter_and_injected_note_offsets(self) -> None:
        result = render_file_result(self.header + "AskUserQuestion\n", self.path, "pi-roam", self.inventory)
        self.assertTrue(result.content.startswith("---\nname: demo-check\ndescription: Check\n---\nFor bare CLI"))
        self.assertEqual([(f.line, f.text) for f in result.findings], [(7, "AskUserQuestion")])

    def test_bin_guidance_cannot_rescue_empty_host_specific_body(self) -> None:
        self.skill.write_text(self.header + "{% if build.host != 'pi-roam' %}Check.{% endif %}\n")
        preflight_pi(self.inventory, host="pi")
        with self.assertRaisesRegex(ValueError, "no instructions"):
            preflight_pi(self.inventory, host="pi-roam")
        with self.assertRaisesRegex(ValueError, "Unsupported Pi host"):
            preflight_pi(self.inventory, host="codex")
