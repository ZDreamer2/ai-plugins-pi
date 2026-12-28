# ai-sessions User Guide

Welcome to `ai-sessions` — a system that indexes your local coding-agent sessions (Antigravity CLI and Pi) into SQLite so AI can help you collect anomaly leads, resolve them systematically, and verify whether your setup changes actually work.

## Two Databases

Raw session logs stay on disk as the source of truth. `ai-sessions` maintains two small SQLite files under `~/.local/share/ai-sessions/` (overridable via `--db-dir` or `AI_SESSIONS_DIR`):

- **`sessions.db`** — Rebuildable factual index of sessions, cleaned human prompts, tool calls/errors, model usage, and cross-harness delegation links (with common secrets redacted). Safe to wipe and rebuild anytime.
- **`retrospectives.db`** — Durable memory of scan runs, tracked leads, evidence quotes, and manual overrides. Linked by stable session IDs, so rebuilding `sessions.db` never loses what you tracked.

---

## 🔄 Overall Workflow

Two structured workflows form a closed loop around **leads**:

1. **Collect leads** → `/ai-sessions scan` sweeps a period (default: 7 days), checks previously fixed `monitoring` leads, surfaces new anomalies, and saves confirmed leads (`open`).
2. **Deal with leads** → `/ai-sessions resolve` works through your tracked leads: investigates root cause, fixes (or hands off to `/ai-doc` / repo edits) and marks `monitoring`, closes verified fixes as `addressed`, or rejects accepted trade-offs as `wontfix`.
3. **Verify next period** → The next `/ai-sessions scan` checks your `monitoring` leads against fresh sessions so you know whether the fix actually worked.

For anything ad-hoc — auditing one weird run, checking a hypothesis, or searching past sessions — just prompt `/ai-sessions <your question>` directly.

---

## 🔎 `/ai-sessions scan` — Analyze a Period & Collect Leads

Sweeps recent sessions to surface recurring prompt repetition, follow-up corrections, tool failures, delegation bottlenecks, and cost outliers — and re-checks any `monitoring` leads from prior runs.

`scan` never edits your `AGENTS.md`, skills, or code, and only writes leads to `retrospectives.db` after you confirm.

**When to use:**
- End of a week or sprint to see what needs attention in your agentic setup
- After fixing leads, to verify whether occurrences actually dropped

**Example prompts:**

```text
/ai-sessions scan
```

Narrow to a window, project, or angle:
```text
/ai-sessions scan last 14d, focus on follow-up corrections and tool errors in newbicotender.ru
```

---

## 🛠️ `/ai-sessions resolve` — Deal With Tracked Leads

Opens your tracked leads in `retrospectives.db` (`open` and `monitoring`) so you can investigate root causes, apply or hand off fixes, verify and close resolved items, or reject trade-offs.

**Lead statuses:** `open` (observed, unaddressed) → `monitoring` (fix applied, watching next scan) → `addressed` (verified gone) or `wontfix` (accepted trade-off).

**When to use:**
- You have `open` leads from a scan and want to fix or triage them
- You applied a fix earlier and want to verify and close a `monitoring` lead
- You want to reject noise (`wontfix`) or override a misattributed session

**Example prompts:**

Review open leads and pick what to tackle:
```text
/ai-sessions resolve
```

Investigate and fix one specific lead:
```text
/ai-sessions resolve pi-subagent-parallel-unsupported-fields
```

Batch status updates and overrides:
```text
/ai-sessions resolve mark agy-rg-command-not-found as monitoring (I symlinked rg), mark routine-approvals as wontfix, and override session 640bd186 as a Herdr child
```

---

## 💬 Freeform Questions & Run Audits

You don’t need a special subcommand for one-off investigations — just describe what you want after `/ai-sessions`:

**Audit a specific run or delegation tree:**
```text
/ai-sessions audit session 32683e68 and its spawned children
```

**Test a hypothesis or compare models:**
```text
/ai-sessions compare average tool calls and cost between Astra medium and high on plan reviews this week
```

**Recall a past discussion:**
```text
/ai-sessions where did we discuss SearchMode and RowDepth naming?
```

### 💡 Recipe: Evidence-backed doc debugging

Before changing a skill or guide with `/ai-doc`, pull concrete session evidence first:

```text
/ai-sessions check tool errors and retries involving forge-chunk-plan-review-start over the last 14d
```

Then pass those findings into `/ai-doc debug` or `/ai-doc build` so edits target proven friction.

---

For direct CLI commands, flags, and SQL views, see the [CLI reference](docs/CliReference.md).
