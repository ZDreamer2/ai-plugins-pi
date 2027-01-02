---
name: ai-doc-ai-doc-ref
description: Internal
disable-model-invocation: false
---

# Read ai-doc by short name

Run `python3 ./Tools/print-ai-doc-by-ref.py` with one or more reference names (or no arguments to print the registry):

- `AiDocSmells` - Named recurring AiDoc writing smells for critically assessing AiDocs
- `StartSimple` - Iterative documentation approach, start minimal and expand from evidence
- `HumanDoc` - Format specification for human-facing documentation
- `AiDocBaseFormat` - Foundation format for AI-optimized documentation

Read the printed document(s) and use them for the caller's request. An empty or unknown name prints the available-reference registry instead.
