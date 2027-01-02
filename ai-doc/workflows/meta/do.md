# BuildDocMeta Workflow Documentation

## Overview

Create or improve an AiDocMetaDoc with the additional context needed to create or edit its target reliably.

### Input

- Target AiDoc path; the target may be absent, empty or already written
- User's intent, requirements and relevant dialogue context

### Output

- New or improved AiDocMetaDoc following the [AiDocMetaDoc format](../../Formats/MetaDoc/AiDocMetaDoc.format.md)

## Observed Execution Patterns

Under completion momentum, agents glide past unresolved boundary choices - especially when the target does not exist yet - and bake unverified assumptions into the meta.

First drafts also consistently drift into repeating the target, stating implementation or file-organization mechanics as goals, or recording dialogue decisions as constraints. Because each bullet is factually accurate, an in-session reread tends to approve the draft as complete and defensible.

Surface consequential boundary choices before drafting, treat the first draft as provisional, and rely on the fresh-context review to challenge what sounds defensible from inside the session.

## Workflow

### Step 1: Understand the target

Reuse sufficient, current context; read what is missing.

Read [AiDoc terminology](../../Theory/AiDocTerminology.md), [writing principles](../../Theory/AiDocBaseFormat.md) and the [AiDocMetaDoc format](../../Formats/MetaDoc/AiDocMetaDoc.format.md), including its required context.

Read the target if it exists, its companion meta if present, and any `edit-only-context` reference. Read their required sources.

Establish the target's purpose, audience and boundaries from the request, existing documents and relevant surrounding context. The target may be absent or empty.

Choose and read the target's format: use the user's explicit choice, otherwise retain its existing format. If neither is available, select by the target's role:

- Skill: [SKILL](../../Formats/SkillDoc/SKILL.format.md).
- Procedure: [WorkflowDoc](../../Formats/WorkflowDoc/WorkflowDoc.format.md).
- Code guidance: [CodeDoc](../../Formats/CodeDoc/CodeDoc.format.md).
- Format specification: [AiDocFormatDoc](../../Formats/FormatDoc/AiDocFormatDoc.format.md).
- Otherwise: [BaseDoc](../../Formats/BaseDoc/BaseDoc.format.md).

A skill containing a procedure also uses WorkflowDoc. Ask if a requested custom format cannot be located.

Resolve `AI_DOC_PLUGIN/...` from this plugin's root (`../../` relative to this workflow).

Read specialized guidance only IF the user mentions the corresponding term:

- HubDoc: [HubDoc guidance](../../Formats/MetaDoc/HubDocMeta.md).
- ChildDoc: [ChildDoc guidance](../../Formats/MetaDoc/ChildDocMeta.md).
- HubSkill: [HubSkill format](../../Formats/SkillDoc/Types/HubSkill.format.md).
- StartSimple: [StartSimple methodology](../../Theory/StartSimple.md).
- WriteFinal: [WriteFinal principles](../../Theory/WriteFinal.md).

### Step 2: Identify additional authoring context

Identify the overall intent, usage context and important constraints that help an author beyond what the target and existing sources provide. For an absent target, distinguish this context from the content and decisions the future document should own.

Apply the [meta's content boundary](../../Formats/MetaDoc/AiDocMetaDoc.format.md#what-is-document-in-aidocmetadoc-format):

- Keep intent, rationale and constraints when they add value to future authorship.
- Reference existing authorities for domain knowledge and mechanics.
- Leave the actual content, including workflow steps, to the target. Include overlap only when it helps explain the context, not to retain every decision from the dialogue.

Before writing, check for unresolved choices that materially affect the target's purpose, scope, caller contracts, or boundaries with neighboring documents - especially when the target is absent or empty. Surface concrete questions with proposed defaults (consider ask_user_question for structured choices) rather than silently assuming; skip trivial, document-level, or already-settled details.

### Step 3: Write the meta

Create or revise the meta as a complement to the target, giving its author the context needed to make good editing decisions. Place companion metas in the target's `.ai-doc-meta/` directory, and follow the format's structure and [reference rules](../../Formats/MetaDoc/AiDocMetaDoc.format.md#path-references-in-meta-docs). Keep required reading limited to context needed for every authoring session; make conditional references optional.

When adding a meta to a format-only target, record its format in the meta and remove the target's `edit-only-context` property, preserving other frontmatter fields.

### Step 4: Review and revise

Run a fresh-context review of the written meta via subagent:

```text
/skill:ai-doc review meta {target-doc-path}

User messages and session context:
{user-messages-and-session-context}
```

Include all user messages relevant to this document (verbatim or closely preserved) plus sufficient overall session context for the reviewer to reason about the meta when user messages alone do not convey it. Leave out your working trail and rationalizations for how you wrote it.

You own the meta. Treat the returned report as an advisory opinion, not binding orders: weigh each finding in good faith against broader user intent and surrounding context, apply justified revisions, and decline disproportionate or unjustified ones. Default to one pass; if revisions are substantial or subtle enough to warrant another look, follow up with the same reviewer via `subagent` with `steer` for a running child or `resume` for a completed child.

### Step 5: Validate

Run `python3 "<this-workflow-dir>/../../scripts/check_doc" <meta-doc-path>` from the task's working directory and review findings for relevance to the current edit.

Resolve any references outside the helper's inline-link scope so required source references point to available context.
