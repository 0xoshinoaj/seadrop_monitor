"""createClone 發現紀錄去重。"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class SeenClone:
    nft_contract: str
    name: str
    symbol: str
    salt: str
    tx_hash: str
    block_number: int
    first_seen_at: int


class CloneStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS seen_clones (
                nft_contract TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                symbol TEXT NOT NULL,
                salt TEXT NOT NULL,
                tx_hash TEXT NOT NULL,
                block_number INTEGER NOT NULL,
                first_seen_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS factory_cursor (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                last_block INTEGER NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get_cursor(self) -> Optional[int]:
        row = self._conn.execute(
            "SELECT last_block FROM factory_cursor WHERE id = 1"
        ).fetchone()
        return int(row["last_block"]) if row else None

    def set_cursor(self, block_number: int) -> None:
        self._conn.execute(
            """
            INSERT INTO factory_cursor (id, last_block) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET last_block = excluded.last_block
            """,
            (block_number,),
        )
        self._conn.commit()

    def is_seen(self, nft_contract: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM seen_clones WHERE nft_contract = ?",
            (nft_contract.lower(),),
        ).fetchone()
        return row is not None

    def mark_seen(
        self,
        *,
        nft_contract: str,
        name: str,
        symbol: str,
        salt: str,
        tx_hash: str,
        block_number: int,
    ) -> bool:
        now = int(time.time())
        cur = self._conn.execute(
            """
            INSERT OR IGNORE INTO seen_clones (
                nft_contract, name, symbol, salt, tx_hash, block_number, first_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nft_contract.lower(),
                name,
                symbol,
                salt,
                tx_hash.lower(),
                block_number,
                now,
            ),
        )
        self._conn.commit()
        return cur.rowcount > 0
