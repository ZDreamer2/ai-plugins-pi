"""Intent: Harness adapter protocol, options, and sync statistics for ai-sessions.

Usage:
    from ai_sessions.adapters import HarnessAdapter, SyncOptions, SyncStats
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class SyncOptions:
    """Configuration controlling a harness sync pass."""

    since_ms: int | None = None
    full_rebuild: bool = False
    roots: dict[str, Path] = field(default_factory=dict)


@dataclass
class SyncStats:
    """Summary counters returned by an adapter sync pass."""

    harness: str
    files_scanned: int = 0
    files_synced: int = 0
    files_skipped: int = 0
    files_broken: int = 0
    sessions_upserted: int = 0
    events_inserted: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "harness": self.harness,
            "files_scanned": self.files_scanned,
            "files_synced": self.files_synced,
            "files_skipped": self.files_skipped,
            "files_broken": self.files_broken,
            "sessions_upserted": self.sessions_upserted,
            "events_inserted": self.events_inserted,
            "warnings": self.warnings[:20],
            "warning_count": len(self.warnings),
        }


class HarnessAdapter(Protocol):
    """Protocol implemented by each coding-agent harness adapter."""

    harness: str
    adapter_version: str

    def sync(self, conn: sqlite3.Connection, options: SyncOptions) -> SyncStats:
        """Incrementally ingest harness logs into sessions.db."""
        ...


from ._agy import AgyAdapter
from ._pi import PiAdapter

__all__ = [
    "AgyAdapter",
    "HarnessAdapter",
    "PiAdapter",
    "SyncOptions",
    "SyncStats",
]
