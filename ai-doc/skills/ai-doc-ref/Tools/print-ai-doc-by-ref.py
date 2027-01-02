#!/usr/bin/env python3
"""Prints one or more ai-doc plugin files by short reference name, or help.md if missing/unknown."""

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "..", ".."))
HELP_PATH = os.path.join(SCRIPT_DIR, "..", "help.md")

REFS = {
	"AiDocSmells": "workflows/review/AiDocSmells.md",
	"StartSimple": "Theory/StartSimple.md",
	"HumanDoc": "Formats/HumanDoc/HumanDoc.format.md",
	"AiDocBaseFormat": "Theory/AiDocBaseFormat.md",
}


def read_text(path: str) -> str:
	with open(path, "r") as f:
		return f.read()


raw_args = [a.strip() for a in sys.argv[1:] if a.strip()]
seen = set()
args = []
for a in raw_args:
	if a not in seen:
		seen.add(a)
		args.append(a)

if not args:
	print(read_text(HELP_PATH))
	sys.exit(0)

valid = [(name, os.path.join(PLUGIN_ROOT, REFS[name])) for name in args if name in REFS]
unknown = [name for name in args if name not in REFS]

if len(valid) == 1 and not unknown:
	print(read_text(valid[0][1]))
	sys.exit(0)

sections = []
for name, path in valid:
	sections.append(f"=== {name} ===\n\n{read_text(path).rstrip()}")

if unknown:
	if valid:
		sections.append(f"=== Unknown reference(s): {', '.join(unknown)} ===\n\n{read_text(HELP_PATH).rstrip()}")
	else:
		sections.append(read_text(HELP_PATH).rstrip())

print("\n\n".join(sections))
