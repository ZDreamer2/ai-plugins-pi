"""Sync orchestration: run harness adapters, resolve link graph, and compute attributions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._attribution import resolve_attributions
from ._linker import resolve_links
from ._normalize import parse_since_spec
from .adapters import HarnessAdapter, SyncOptions
from .adapters._agy import AgyAdapter
from .adapters._pi import PiAdapter
from .db import open_sessions_db, rebuild_fts


def get_adapters(harnesses: list[str] | None = None) -> list[HarnessAdapter]:
    """Return configured harness adapters, optionally filtered by harness name."""
    all_adapters: list[HarnessAdapter] = [AgyAdapter(), PiAdapter()]
    if not harnesses:
        return all_adapters
    wanted = {h.strip().lower() for h in harnesses if h.strip()}
    selected = [a for a in all_adapters if a.harness in wanted]
    unknown = wanted - {a.harness for a in selected}
    if unknown:
        raise ValueError(f"Unknown harness(es): {', '.join(sorted(unknown))}")
    return selected


def run_sync(
    *,
    db_dir: str | Path | None = None,
    since: str | None = "7d",
    harnesses: list[str] | None = None,
    full_rebuild: bool = False,
    roots: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Incrementally sync sessions, reconcile links, and resolve prompt attributions."""
    since_ms = parse_since_spec(since)
    options = SyncOptions(
        since_ms=since_ms,
        full_rebuild=full_rebuild,
        roots=roots or {},
    )
    adapters = get_adapters(harnesses)
    conn = open_sessions_db(db_dir, attach_retro=True, rebuild=full_rebuild)
    try:
        adapter_results = [adapter.sync(conn, options).to_dict() for adapter in adapters]
        link_counts = resolve_links(conn)
        attr_counts = resolve_attributions(conn)
        if full_rebuild:
            rebuild_fts(conn)
            conn.commit()
        return {
            "since": since,
            "full_rebuild": full_rebuild,
            "adapters": adapter_results,
            "links": link_counts,
            "attributions": attr_counts,
        }
    finally:
        conn.close()
