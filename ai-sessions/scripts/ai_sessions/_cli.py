"""Command-line interface for ai-sessions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from ._normalize import parse_since_spec
from ._queries import (
    query_drill,
    query_friction,
    query_graph,
    query_prompts,
    query_search,
    query_sql,
    query_summary,
    query_tools,
)
from ._retro import (
    add_annotation,
    finish_run,
    link_pattern_occurrence,
    list_patterns,
    set_override,
    start_run,
    upsert_pattern,
)
from ._sync import run_sync
from .db import open_retro_db, open_sessions_db


def _print_output(data: Any, fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    # Compact markdown-friendly view
    if isinstance(data, dict):
        print(_dict_to_md(data))
    elif isinstance(data, list):
        print(_list_to_md(data))
    else:
        print(str(data))


def _list_to_md(items: list[Any]) -> str:
    if not items:
        return "_(empty)_"
    if all(isinstance(x, dict) for x in items):
        cols = list(items[0].keys())
        header = "| " + " | ".join(cols) + " |"
        sep = "| " + " | ".join("---" for _ in cols) + " |"
        rows = []
        for item in items:
            vals = [str(item.get(c, "")).replace("\n", " ")[:120] for c in cols]
            rows.append("| " + " | ".join(vals) + " |")
        return "\n".join([header, sep, *rows])
    return "\n".join(f"- {x}" for x in items)


def _dict_to_md(data: dict[str, Any]) -> str:
    lines: list[str] = []
    for k, v in data.items():
        if isinstance(v, list):
            lines.append(f"## {k}")
            lines.append(_list_to_md(v))
            lines.append("")
        elif isinstance(v, dict):
            lines.append(f"## {k}")
            for sk, sv in v.items():
                lines.append(f"- **{sk}**: {sv}")
            lines.append("")
        else:
            lines.append(f"- **{k}**: {v}")
    return "\n".join(lines).strip()


def _parse_seq_range(spec: str | None) -> tuple[int | None, int | None]:
    if not spec:
        return None, None
    if ":" in spec:
        a, b = spec.split(":", 1)
        return (int(a) if a.strip() else None, int(b) if b.strip() else None)
    val = int(spec)
    return val, val


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-sessions",
        description="Local multi-harness agent session indexing, analytics, and retrospectives.",
    )
    parser.add_argument("--db-dir", default=None, help="Database directory (default: ~/.local/share/ai-sessions)")
    parser.add_argument("--format", choices=("json", "md"), default="json", help="Output format")

    sub = parser.add_subparsers(dest="command", required=True)

    # sync
    p_sync = sub.add_parser("sync", help="Incrementally sync local harness logs into sessions.db")
    p_sync.add_argument("--since", default="7d", help="Relative window (e.g. 7d, 24h, all) or ISO date")
    p_sync.add_argument("--harness", action="append", default=None, help="Harness to sync (repeatable: agy, pi)")
    p_sync.add_argument("--full", action="store_true", help="Rebuild sessions.db from scratch (preserves retrospectives.db)")

    # summary
    p_sum = sub.add_parser("summary", help="High-level session, model, skill, delegation, and time-of-day summary")
    p_sum.add_argument("--since", default="7d")
    p_sum.add_argument("--project", default=None)
    p_sum.add_argument("--harness", default=None)
    p_sum.add_argument("--human-only", action="store_true")

    # prompts
    p_pr = sub.add_parser("prompts", help="Query clean prompts and repetition clusters")
    p_pr.add_argument("--since", default="7d")
    p_pr.add_argument("--kind", choices=("initial", "followup", "steering", "all"), default="all")
    p_pr.add_argument("--sender", choices=("human", "session", "unknown", "all"), default="human")
    p_pr.add_argument("--project", default=None)
    p_pr.add_argument("--harness", default=None)
    p_pr.add_argument("--limit", type=int, default=100)
    p_pr.add_argument("--group-repeats", action="store_true")

    # tools
    p_tl = sub.add_parser("tools", help="Tool usage, shell command heads, error rates, retry loops, and file hotspots")
    p_tl.add_argument("--since", default="7d")
    p_tl.add_argument("--project", default=None)
    p_tl.add_argument("--harness", default=None)
    p_tl.add_argument("--limit", type=int, default=20)

    # friction
    p_fr = sub.add_parser("friction", help="Rank rough/outlier sessions by heuristic friction score")
    p_fr.add_argument("--since", default="7d")
    p_fr.add_argument("--project", default=None)
    p_fr.add_argument("--harness", default=None)
    p_fr.add_argument("--human-only", action="store_true")
    p_fr.add_argument("--limit", type=int, default=15)

    # graph
    p_gr = sub.add_parser("graph", help="Show multi-harness session link graph for a session")
    p_gr.add_argument("session", help="Session UID, native ID, or unique prefix")

    # drill
    p_dr = sub.add_parser("drill", help="Inspect compact trace or raw JSONL line of a session")
    p_dr.add_argument("session", help="Session UID, native ID, or unique prefix")
    p_dr.add_argument("--seq", default=None, help="Sequence range START:END or single seq")
    p_dr.add_argument("--max-chars", type=int, default=400)
    p_dr.add_argument("--raw-line", type=int, default=None, help="Fetch exact raw line/step via byte_offset")

    # search
    p_se = sub.add_parser("search", help="Full-text FTS5 search")
    p_se.add_argument("query", help="FTS5 query string")
    p_se.add_argument("--scope", choices=("user", "agent", "messages", "commands", "errors"), default="user")
    p_se.add_argument("--since", default="all")
    p_se.add_argument("--limit", type=int, default=25)

    # sql
    p_sq = sub.add_parser("sql", help="Run read-only SQL against sessions.db (with retro attached)")
    p_sq.add_argument("query", help="Read-only SELECT/WITH/EXPLAIN/PRAGMA SQL")
    p_sq.add_argument("--limit", type=int, default=200)

    # retro
    p_re = sub.add_parser("retro", help="Manage durable retrospective runs, annotations, patterns, and overrides")
    rsub = p_re.add_subparsers(dest="retro_cmd", required=True)

    p_rs = rsub.add_parser("run-start", help="Start an analysis run")
    p_rs.add_argument("--kind", default="retro")
    p_rs.add_argument("--model", default=None)
    p_rs.add_argument("--prompt-version", default=None)
    p_rs.add_argument("--since", default=None)

    p_rf = rsub.add_parser("run-finish", help="Finish an analysis run")
    p_rf.add_argument("run_id", type=int)
    p_rf.add_argument("--status", default="completed")
    p_rf.add_argument("--summary", default=None)

    p_an = rsub.add_parser("annotate", help="Add an annotation to a session/message/tool_call/link")
    p_an.add_argument("--target-kind", required=True)
    p_an.add_argument("--target-uid", required=True)
    p_an.add_argument("--facet", required=True)
    p_an.add_argument("--value", required=True, help="JSON value or plain string")
    p_an.add_argument("--run-id", type=int, default=None)
    p_an.add_argument("--confidence", type=float, default=None)
    p_an.add_argument("--explanation", default=None)

    p_pu = rsub.add_parser("pattern-upsert", help="Create or update a named recurring pattern")
    p_pu.add_argument("--key", required=True)
    p_pu.add_argument("--title", required=True)
    p_pu.add_argument("--description", required=True)
    p_pu.add_argument("--category", required=True)
    p_pu.add_argument("--status", default="open")
    p_pu.add_argument("--recommendation", default=None)

    p_pl = rsub.add_parser("pattern-link", help="Link an occurrence/evidence to a pattern")
    p_pl.add_argument("--pattern-key", required=True)
    p_pl.add_argument("--target-kind", required=True)
    p_pl.add_argument("--target-uid", required=True)
    p_pl.add_argument("--run-id", type=int, default=None)
    p_pl.add_argument("--confidence", type=float, default=None)
    p_pl.add_argument("--quote", default=None)
    p_pl.add_argument("--evidence-json", default=None)

    p_lp = rsub.add_parser("patterns", help="List tracked patterns")
    p_lp.add_argument("--status", default=None)
    p_lp.add_argument("--category", default=None)

    p_ov = rsub.add_parser("override", help="Record a manual override")
    p_ov.add_argument("--target-kind", required=True)
    p_ov.add_argument("--target-uid", required=True)
    p_ov.add_argument("--facet", required=True)
    p_ov.add_argument("--value", required=True)
    p_ov.add_argument("--reason", default=None)

    return parser


def _parse_json_or_str(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_dir = Path(args.db_dir) if args.db_dir else None

    if args.command == "sync":
        res = run_sync(
            db_dir=db_dir,
            since=args.since,
            harnesses=args.harness,
            full_rebuild=args.full,
        )
        _print_output(res, args.format)
        return 0

    if args.command == "retro":
        conn = open_retro_db(db_dir)
        try:
            rc = args.retro_cmd
            if rc == "run-start":
                win_start = parse_since_spec(args.since) if args.since else None
                run_id = start_run(
                    conn,
                    kind=args.kind,
                    model=args.model,
                    prompt_version=args.prompt_version,
                    window_start=win_start,
                )
                _print_output({"run_id": run_id}, args.format)
            elif rc == "run-finish":
                _print_output(finish_run(conn, args.run_id, status=args.status, summary_md=args.summary), args.format)
            elif rc == "annotate":
                aid = add_annotation(
                    conn,
                    target_kind=args.target_kind,
                    target_uid=args.target_uid,
                    facet=args.facet,
                    value=_parse_json_or_str(args.value),
                    run_id=args.run_id,
                    confidence=args.confidence,
                    explanation=args.explanation,
                )
                _print_output({"annotation_id": aid}, args.format)
            elif rc == "pattern-upsert":
                pid = upsert_pattern(
                    conn,
                    key=args.key,
                    title=args.title,
                    description=args.description,
                    category=args.category,
                    status=args.status,
                    recommendation=args.recommendation,
                )
                _print_output({"pattern_id": pid, "key": args.key}, args.format)
            elif rc == "pattern-link":
                ev = json.loads(args.evidence_json) if args.evidence_json else None
                oid = link_pattern_occurrence(
                    conn,
                    pattern_key=args.pattern_key,
                    target_kind=args.target_kind,
                    target_uid=args.target_uid,
                    run_id=args.run_id,
                    confidence=args.confidence,
                    quote=args.quote,
                    evidence=ev,
                )
                _print_output({"occurrence_id": oid}, args.format)
            elif rc == "patterns":
                _print_output(list_patterns(conn, status=args.status, category=args.category), args.format)
            elif rc == "override":
                _print_output(
                    set_override(
                        conn,
                        target_kind=args.target_kind,
                        target_uid=args.target_uid,
                        facet=args.facet,
                        value=_parse_json_or_str(args.value),
                        reason=args.reason,
                    ),
                    args.format,
                )
        finally:
            conn.close()
        return 0

    conn = open_sessions_db(db_dir, attach_retro=True, readonly=False)
    try:
        if args.command == "summary":
            out: Any = query_summary(
                conn,
                since_ms=parse_since_spec(args.since),
                project=args.project,
                harness=args.harness,
                human_only=args.human_only,
            )
        elif args.command == "prompts":
            out = query_prompts(
                conn,
                since_ms=parse_since_spec(args.since),
                kind=args.kind,
                sender=args.sender,
                project=args.project,
                harness=args.harness,
                limit=args.limit,
                group_repeats=args.group_repeats,
            )
        elif args.command == "tools":
            out = query_tools(
                conn,
                since_ms=parse_since_spec(args.since),
                harness=args.harness,
                project=args.project,
                limit=args.limit,
            )
        elif args.command == "friction":
            out = query_friction(
                conn,
                since_ms=parse_since_spec(args.since),
                harness=args.harness,
                project=args.project,
                human_only=args.human_only,
                limit=args.limit,
            )
        elif args.command == "graph":
            out = query_graph(conn, args.session)
        elif args.command == "drill":
            s_start, s_end = _parse_seq_range(args.seq)
            out = query_drill(
                conn,
                args.session,
                seq_start=s_start,
                seq_end=s_end,
                max_chars=args.max_chars,
                raw_line=args.raw_line,
            )
        elif args.command == "search":
            out = query_search(
                conn,
                args.query,
                scope=args.scope,
                since_ms=parse_since_spec(args.since),
                limit=args.limit,
            )
        elif args.command == "sql":
            out = query_sql(conn, args.query, limit=args.limit)
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
        _print_output(out, args.format)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
