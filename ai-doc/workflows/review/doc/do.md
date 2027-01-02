# Review AiDoc Workflow

## Overview

Perform a fresh-context, read-only review of an AI-facing document (or small related set) and return concrete advisory observations for the caller to weigh.

### Input

- One AI-facing document path, or a small related set of paths
- Relevant user messages, surrounding session context, or narrower review focus

### Output

- Read-only advisory report of concrete, passage-grounded findings, or an explicit clean pass

## Workflow

### Step 1: Gather context

Read each target document in full, and check its uncommitted Git changes with:

```bash
python3 "<this-workflow-dir>/../../../scripts/diff_doc" <target-doc-path>
```

Reuse sufficient, current context; read what is missing:

- [Documentation usefulness](../../../Theory/docs-usefulness.md) - Owns macro usefulness, arrival-context, and document-boundary criteria
- [AiDoc smells](../AiDocSmells.md) - Owns recurring prose smells

Check each target's companion meta (`dir/name.md` -> `dir/.ai-doc-meta/name.meta.md`) and referenced format or `edit-only-context` frontmatter when present; a missing meta or format is normal and does not block review. Resolve `AI_DOC_PLUGIN/...` from this plugin's root (`../../../` relative to this workflow). Inspect linked neighboring docs, callers, or referenced code as needed to understand the intended reader's arrival context and verify ownership or factual claims.

### Step 2: Assess the documentation

Start from the provided user and session context, alongside any companion meta, format, and referenced code or docs, to understand what the documentation needs to achieve. Judge each target from its intended runtime reader's perspective - runtime readers never see the companion meta, format doc, or this conversation.

Apply [Documentation usefulness](../../../Theory/docs-usefulness.md), [AiDoc smells](../AiDocSmells.md), and any referenced format's validation rules to concrete passages, flagging factual contradictions with referenced code, docs, meta, or format:

- When uncommitted changes or a caller focus are present, anchor findings on those changes or that focus and how they interact with the rest of the document rather than surfacing unrelated legacy debt.
- When reviewing a related set, also assess the set together for ownership boundaries, duplication, and combined reading effort across the files.
- Companion meta and format serve as reference rather than the audit subject; note briefly only when the document or its changes appear to leave the companion meta out of sync.
- Treat a clean pass as a valid outcome; every suggested addition taxes future readers, so skip speculative caveats, completeness demands, or stylistic nitpicks.

### Step 3: Report findings

MUST NOT edit any file.

The caller weighs this report to decide what to change, so extra commentary dilutes real challenges. Surface only observations worth weighing - citing the specific passage (or cross-document boundary) and explaining why it hurts or misleads the intended reader - or state plainly that the documentation passes cleanly.
