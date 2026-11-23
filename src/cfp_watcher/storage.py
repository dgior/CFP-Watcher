"""SQLite persistence and deduplication store for seen opportunities."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from cfp_watcher.models import Opportunity


_SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunities (
    uid TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    organization TEXT NOT NULL,
    deadline TEXT,
    modality TEXT NOT NULL,
    url TEXT NOT NULL,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL
);
"""


class OpportunityStore:
    """Local SQLite store tracking seen opportunities to prevent duplicate alerts."""

    def __init__(self, db_path: str | Path) -> None:
        raw_path = str(db_path)
        if raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(raw_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def __enter__(self) -> OpportunityStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def is_seen(self, uid: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM opportunities WHERE uid = ? LIMIT 1",
            (uid,),
        ).fetchone()
        return row is not None

    def filter_new(self, opportunities: list[Opportunity]) -> list[Opportunity]:
        """Return unseen opportunities while also deduplicating within the current batch."""
        seen_in_batch: set[str] = set()
        fresh: list[Opportunity] = []

        for opp in opportunities:
            if opp.uid in seen_in_batch or self.is_seen(opp.uid):
                continue
            seen_in_batch.add(opp.uid)
            fresh.append(opp)
        return fresh

    def save_many(self, opportunities: list[Opportunity], notified: bool = False) -> int:
        """Persist opportunities with INSERT OR IGNORE and return newly inserted row count."""
        if not opportunities:
            return 0

        now_iso = datetime.now(timezone.utc).isoformat()
        rows = [
            (
                opp.uid,
                opp.title,
                opp.organization,
                opp.deadline.isoformat() if opp.deadline else None,
                opp.modality,
                opp.url,
                opp.source,
                opp.category,
                opp.score,
                1 if notified else 0,
                now_iso,
            )
            for opp in opportunities
        ]

        before = self._conn.total_changes
        self._conn.executemany(
            """
            INSERT OR IGNORE INTO opportunities (
                uid, title, organization, deadline, modality,
                url, source, category, score, notified, first_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        self._conn.commit()
        return self._conn.total_changes - before

    def mark_notified(self, uids: list[str]) -> None:
        """Mark stored opportunities as already alerted."""
        if not uids:
            return
        placeholders = ",".join("?" for _ in uids)
        self._conn.execute(
            f"UPDATE opportunities SET notified = 1 WHERE uid IN ({placeholders})",
            uids,
        )
        self._conn.commit()

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()
        return int(row[0]) if row else 0
