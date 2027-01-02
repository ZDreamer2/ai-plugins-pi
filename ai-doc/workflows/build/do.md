# BuildDoc Workflow Documentation

## Overview

Create or improve an AiDoc using its authoring context and format requirements.

### Input
- Target AiDoc path to create or improve
- Optional: User considerations about AiDoc, what to add/improve

### Output
- New or improved AiDoc that complies with its format and any AiDocMetaDoc context

## Observed Execution Patterns

Builds tend to carry too much gathered context into the first draft: individually correct caveats, generic good practice, exhaustive detail, and session-local terminology accumulate, making the draft look complete and defensible from inside the session.

Treat the first draft as provisional and rely on the fresh-context review to challenge cold-reader clarity, bloat, and fit for the intended reader.

## Workflow

### Step 1: Gather context

Reuse sufficient, current context throughout; read what is missing.

Read [AiDoc terminology](../../Theory/AiDocTerminology.md), [AiDoc writing principles](../../Theory/AiDocBaseFormat.md), the target if it exists, its companion AiDocMetaDoc in `.ai-doc-meta/` if present, and any `edit-only-context` reference.

If neither a companion meta nor `edit-only-context` is present, create the companion meta first via [AiDocMetaDoc creation workflow](../meta/do.md) (forwarding any user-specified format) and reuse the loaded context.

Identify the AiDocFormatDoc from that context or the user's request; if none is available, ask before proceeding. Resolve `AI_DOC_PLUGIN/...` from this plugin's root (`../../` relative to this workflow).

Read the identified AiDocFormatDoc together with any meta's `MUST read` sources (and relevant `MAY read` sources as needed). Then read all `MUST read` foundation documents listed in the AiDocFormatDoc, plus applicable `SHOULD read` or optional context.

### Step 2: Analyze and clarify

Ensure all context from Step 1 is gathered BEFORE this step — incomplete context leads to flawed analysis.

- Analyze complexity, structure, and requirements based on gathered context
- IF ambiguities, missing information, or assumptions need validation THEN
	- Clarify with user before proceeding
	- Consider ask_user_question for structured clarification

### Step 3: Plan and execute

- Create or improve AiDoc based on analysis
- Write document references as Markdown links following [reference path rules](../../Theory/References/ReferencePathManagement.md); required reading is carried by the section or sentence

### Step 4: Review and revise

Run a fresh-context review of the target via subagent - or, if a meta reviewer for this target from [AiDocMetaDoc creation workflow](../meta/do.md) already holds this session's intent context, continue that reviewer via `subagent` with `steer` for a running child or `resume` for a completed child:

```text
/skill:ai-doc review {target-doc-path}

User messages and session context:
{user-messages-and-session-context}
```

Include all user messages relevant to this document (verbatim or closely preserved) plus sufficient overall session context for the reviewer to reason deeply about the doc (or, when continuing this target's meta reviewer, what changed or was added since the meta review - noting if the meta was revised so it re-reads the current meta). Leave out your working trail and rationalizations for how you wrote it.

You own the target document. Treat the returned report as an advisory opinion, not binding orders: weigh each finding in good faith against the target's meta, format, user intent, and surrounding context, apply justified revisions, and decline disproportionate or unjustified ones. Update the companion meta if your changes leave it out of sync.

Default to one pass; if revisions are substantial or subtle enough to warrant another look, follow up with the same reviewer via `subagent` with `steer` for a running child or `resume` for a completed child.

### Step 5: Validate

Run `python3 "<this-workflow-dir>/../../scripts/check_doc" <target-doc-path> [<updated-meta-path>]` from the task's working directory and review findings for relevance to the current edit.

Verify any document references outside the helper's inline-link scope so required references resolve to available context.

## Key Principles

- Do not duplicate general formatting rules - reference format documents
- Preserve the document's purpose using the request, target and available editing context
