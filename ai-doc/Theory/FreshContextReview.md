# Fresh-Context Review

## The review dynamic

Self-review inside a working session hits a ceiling mainly because of competing goals and completion momentum: an agent wrapping up a task optimizes to finish what it built, so embedded review steps compress into confirmation passes rather than real skepticism.

Sending a separate subagent a dedicated critical prompt carries most of the weight in breaking that plateau. The reviewer starts with one focused objective - challenge the artifact - and its report returns as an external prompt that pulls the author out of wrap-up mode to weigh concrete objections.

"Fresh context" here means a fresh critical prompt and clean attention, not starving the reviewer of context. To produce deep findings rather than shallow surface nits, the reviewer needs solid context on user intent, the problem being solved, constraints, and the surrounding domain or codebase. The author's own working trail, exploration noise, and rationalizations for past choices can muddy the review or anchor it in the author's framing, so callers usually leave them out.

Within this loop, the author owns the artifact and its edits, holds broader session and user rapport, and treats returned findings as advisory opinion rather than binding orders or a blocking gate. The reviewer operates read-only and stays bounded.

## Writing caller guides

Guides instructing an authoring or executing agent to invoke a fresh-context review should cover four practical points:

- Concrete invocation prompt: include a reusable subagent prompt example via ${AGENT_SUBAGENT_TOOL} starting with the review skill invocation and explicit placeholders for the artifact and context. Anchoring in the skill entry point avoids brittle internal file paths and keeps callers consistent.
- Deep context without author trail: specify what substantive context the reviewer needs to reason deeply (such as requirements, user intent, or surrounding task context not already on disk) while leaving out the author's working trail and rationalizations for past choices.
- Advisory reconciliation: make clear that the author owns the artifact and treats findings as advisory opinion rather than binding orders.
- Bounded follow-ups via the same reviewer: default to one pass; when revisions warrant another look, prefer continuing the same reviewer via ${AGENT_SUBAGENT_FOLLOWUP_TOOL} to preserve deep context and avoid fresh-reviewer oscillation.

Example invocation prompt (delegating via ${AGENT_SUBAGENT_TOOL}):

```text
${AGENT_SKILL(example)} review {artifact-path}
{relevant-context-or-focus}
```

Example reconciliation phrasing:

```text
You own the artifact. Treat returned findings as advisory opinion, not binding orders: weigh each finding in good faith, apply justified changes, and decline disproportionate or unjustified ones. Default to one pass; if revisions warrant another look, follow up with the same reviewer via ${AGENT_SUBAGENT_FOLLOWUP_TOOL}.
```

## Writing reviewer guides

Guides defining how a fresh-context reviewer operates should cover three practical points:

- Read-only opinion: inspect and report without editing artifacts out from under the author.
- Grounded in intent and reality: assess the artifact against the stated goal, requirements, and surrounding system (codebase, neighboring artifacts, or standards) rather than judging it in isolation.
- Concrete, high-signal reporting: ground every finding in a specific location and impact, and treat a clean pass as a valid outcome because every extra item costs caller attention.

Example reporting phrasing:

```text
MUST NOT edit any file.

The caller weighs this report to decide what to change, so praise, passing-item recaps, and speculative suggestions dilute real challenges. Surface only observations worth weighing - citing the specific code, passage, or behavior and what breaks, misses intent, or misleads - or state plainly that it passes cleanly.
```
