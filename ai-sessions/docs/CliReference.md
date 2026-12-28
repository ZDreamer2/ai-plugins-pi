# ai-sessions CLI Reference

## Overview

Command and schema reference for `../scripts/ai-sessions`. Databases live in `~/.local/share/ai-sessions/` by default (`sessions.db` rebuildable projection + `retrospectives.db` durable annotations), overridable via `--db-dir` or `AI_SESSIONS_DIR`.

Global flags precede the subcommand: `--db-dir <path>` and `--format json|md` (default `json`). Most query commands accept `--since <window|YYYY-MM-DD|all>`, `--project <key>`, `--harness <agy|pi>`, and `--limit <n>`. Run `<subcommand> --help` for full option lists.

## Commands

- `sync [--since 7d] [--harness agy|pi] [--full]` - Incrementally ingest logs, reconcile session links, and compute prompt attributions. `--full` rebuilds `sessions.db` while preserving `retrospectives.db`.
- `summary [--human-only]` - Session counts by harness and initiator, workspace distribution, durations, models/cache/cost, top skills, delegation links, and hourly activity.
- `prompts [--kind initial|followup|steering|all] [--sender human|session|unknown|all] [--group-repeats]` - Clean prompts (default `--sender human`) with optional exact and template repetition clusters.
- `tools` - Tool counts/error rates, shell `command_head` stats, consecutive retry loops, most-read/edited files, largest outputs, and slowest calls.
- `friction [--human-only]` - Ranked outlier sessions by follow-ups, tool errors, and compactions.
- `graph <session_uid_or_prefix>` - Multi-harness ancestor/descendant delegation graph.
- `drill <session_uid_or_prefix> [--seq START:END] [--max-chars N] [--raw-line N]` - Compact session trace, or direct byte-offset lookup of one raw JSONL line/step.
- `search <fts_query> [--scope user|agent|messages|commands|errors]` - Full-text FTS5 search (`unicode61` tokenizer, prefix `1 2 3`).
- `sql "<read-only query>"` - Read-only `SELECT`/`WITH`/`EXPLAIN`/`PRAGMA` query with `retrospectives.db` attached as `retro`.
- `retro run-start|run-finish|annotate|pattern-upsert|pattern-link|patterns|override` - Manage durable runs, annotations, tracked leads (`patterns` table), evidence occurrences, and manual overrides in `retrospectives.db`.

## Key SQL Views and Conventions

Timestamps (`started_at`, `last_event_at`, `occurred_at`) are UTC integer epoch milliseconds. Monetary values (`cost_micros`) are integer USD x 1,000,000 (`NULL` when unreported, such as Antigravity).

- `v_sessions_summary` - One row per session with `initiator`, `spawn_channel`, `duration_ms`, message/tool/error/compaction counts, `primary_model`, tokens, and `cost_micros`.
- `v_human_prompts` - All user-role messages joined to `prompt_texts` (`clean_text`, `normalized_hash`, `template_text`, `template_hash`), `prompt_attributions` (`sender_kind`, `attribution_method`), and `turn_index`. Filter `sender_kind = 'human'` when isolating human input.
- `v_session_graph` - Directed `session_links` (`kind`, `channel`, `resolution`, `confidence`) joined to source and target session metadata.
- `v_tool_errors` - Failed or non-zero-exit tool results joined to `tool_calls` and `shell_commands`.
- `retro.analysis_runs`, `retro.annotations`, `retro.patterns`, `retro.pattern_occurrences`, `retro.manual_overrides` - Durable retrospective tables keyed by stable entity UIDs (`{harness}:{namespace}:{native_id}`).
