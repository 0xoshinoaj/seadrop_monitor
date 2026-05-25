"""輪詢 OpenSea upcoming drops 時的去重紀錄。"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional


@dataclass(frozen=True)
class SeenDrop:
    collection_slug: str
    contract_address: str
    chain: str
    first_seen_at: int


class DropPollStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS seen_drops (
                collection_slug TEXT PRIMARY KEY,
                contract_address TEXT NOT NULL,
                chain TEXT NOT NULL,
                first_seen_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_seen_drops_contract
                ON seen_drops(contract_address);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def is_seen(self, slug: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM seen_drops WHERE collection_slug = ?",
            (slug.strip(),),
        ).fetchone()
        return row is not None

    def mark_seen(self, slug: str, contract_address: str, chain: str) -> bool:
        now = int(time.time())
        cur = self._conn.execute(
            """
            INSERT OR IGNORE INTO seen_drops (
                collection_slug, contract_address, chain, first_seen_at
            ) VALUES (?, ?, ?, ?)
            """,
            (slug.strip(), contract_address.lower(), chain, now),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def count_seen(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS c FROM seen_drops").fetchone()
        return int(row["c"])

    def list_recent(self, *, limit: int = 20) -> List[SeenDrop]:
        rows = self._conn.execute(
            """
            SELECT collection_slug, contract_address, chain, first_seen_at
            FROM seen_drops
            ORDER BY first_seen_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [
            SeenDrop(
                collection_slug=r["collection_slug"],
                contract_address=r["contract_address"],
                chain=r["chain"],
                first_seen_at=int(r["first_seen_at"]),
            )
            for r in rows
        ]
