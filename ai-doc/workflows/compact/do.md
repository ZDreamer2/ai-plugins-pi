# AiDoc Compaction Workflow

## Overview

Reduce the effort of reading an AiDoc while preserving what its intended reader needs to understand and act.

### Input

- Target AiDoc path
- Optional user emphasis or constraints

### Output

- Improved documentation and aligned metas and references, optionally including satellites; an unchanged result is valid
- Brief report of meaningful changes or reasons for leaving the document unchanged

## Workflow

### Step 1: Establish context

Reuse sufficient, current context already available; read what is missing.

- Read [AiDoc terminology](../../Theory/AiDocTerminology.md) and [writing principles](../../Theory/AiDocBaseFormat.md).
- Read the target's AiDocMetaDoc if present. Read its AiDocFormatDoc and all required sources listed in either document.
- Read relevant optional sources as needed. Resolve `AI_DOC_PLUGIN/...` from this plugin's root (`../../` relative to this workflow); other document references are relative to their containing document.
- Read the complete current target and [documentation usefulness guidance](../../Theory/docs-usefulness.md).

Inspect the target and meta's uncommitted Git changes when available:

```bash
python3 ../../scripts/diff_doc <target-doc-path>
```

Resolve the helper path from this workflow's directory, not the shell's current directory. The target argument is relative to the shell's current directory or absolute. New files are reported by status only; their current contents provide the material to assess.

### Step 2: Assess content and boundaries

Apply usefulness guidance with the target's role, goals, usage context and altitude in mind:

- Assess what earns its reading cost across the whole document. Give recent changes particular scrutiny, including their effects on surrounding content and changes to the meta.
- Consider whether satellite extraction would improve combined reading and navigation effort while leaving the main document useful on its own.

Resolve material uncertainty about intent with the user before making dependent changes. Ordinary edits need no separate approval gate.

### Step 3: Apply justified changes

Revise the target and directly affected documentation according to the assessment, preserving the intended purpose and essential meaning. Leave content unchanged where editing would not improve usefulness.

When satellite extraction is justified, treat the main document, satellites and
metas as one editing family:

- Create each satellite through the [AiDoc creation workflow](../build/do.md), which establishes its companion meta first.
- Transfer the detail and adjust the main document's explanation and links. Retain the compact local explanation its reader needs; useful overlap with fuller satellite detail is acceptable.

Nested workflows reuse shared context and gather only what is missing. When invoking builds, defer their fresh-context doc review to this workflow's family-wide review in Step 4. Align directly affected metas and references with the resulting documentation.

### Step 4: Review, validate and report

When changes were made, run a family-wide fresh-context review across the main document and any created or revised satellites via subagent:

```text
/skill:ai-doc review {main-doc-path} [{satellite-path} ...]

User messages and session context:
{user-messages-and-session-context}
```

Include relevant user messages and surrounding compaction context; leave out your working trail and rationalizations for how you wrote it.

You own the documentation set. Treat returned findings as advisory opinion, not binding orders: weigh each finding in good faith against each document's purpose, meta, format, and [documentation usefulness guidance](../../Theory/docs-usefulness.md), apply justified revisions, and decline disproportionate or unjustified ones. Update affected companion metas if revisions leave them out of sync. Default to one pass; if revisions are substantial or subtle enough to warrant another look, follow up with the same reviewer via `subagent` with `steer` for a running child or `resume` for a completed child.

Run `python3 "<this-workflow-dir>/../../scripts/check_doc" <main-doc> [<satellite> ...] [<meta> ...]` from the task's working directory, explicitly listing each edited Markdown document for full validation. Review findings for relevance rather than treating unrelated pre-existing issues as required compaction work, and verify any references outside the helper's inline-link scope.

Briefly report meaningful cuts or extractions, including satellite paths and unresolved concerns. If the document remains unchanged, explain why.
