# Review AiDocMetaDoc Workflow

## Overview

Perform a fresh-context, read-only review of an AiDocMetaDoc and return concrete advisory observations for the caller to weigh.

### Input

- Target AiDoc path; the target may be absent, empty, or already written
- Relevant user messages and surrounding session context

### Output

- Read-only advisory report of concrete, passage-grounded findings, or an explicit clean pass

## Workflow

### Step 1: Gather context

Read the companion meta (`dir/name.md` -> `dir/.ai-doc-meta/name.meta.md`) and, if it exists and has content, the target AiDoc itself. Do not review the target's own quality; it serves only as the baseline for judging what the meta adds.

Reuse sufficient, current context; read what is missing:

- [AiDocMetaDoc format](../../../Formats/MetaDoc/AiDocMetaDoc.format.md) and its required context - Owns the meta content standard
- [AiDoc smells](../AiDocSmells.md) - Owns recurring prose smells

Inspect the target's referenced AiDocFormatDoc, linked neighboring documents, or known callers as needed to verify boundary claims, reading-list justification, usage claims, or contradictions. Resolve `AI_DOC_PLUGIN/...` from this plugin's root (`../../../` relative to this workflow).

### Step 2: Assess the meta

Start from the provided user and session context, the target (if present), and its referenced docs to establish what enduring purpose, constraints, and boundaries a future editor needs to preserve. Judge the meta from that future editor's perspective - someone who will see the meta and target, but never this conversation.

Apply the [AiDocMetaDoc validation rules](../../../Formats/MetaDoc/AiDocMetaDoc.format.md#validation-rules) and [AiDoc smells](../AiDocSmells.md) to concrete passages, challenging both where the meta misses or contradicts that baseline and where passages fail to earn their place for that future editor.

Treat a clean pass as a valid outcome; every extra line in a meta taxes future editing sessions, so skip speculative constraints, extra reading links, or nitpicking wording that already works.

### Step 3: Report findings

MUST NOT edit any file.

The caller weighs this report to decide what to change, so extra commentary dilutes real challenges. Surface only observations worth weighing - citing the specific passage and what fails or misses the standard for a future editor - or state plainly that the meta passes cleanly.
