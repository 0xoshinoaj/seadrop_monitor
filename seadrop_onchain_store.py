"""鏈上 PublicDrop 設定去重（偵測變更）。"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class StoredPublicDrop:
    chain_key: str
    nft_contract: str
    fingerprint: str
    updated_at: int


class OnchainConfigStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS public_drop_snapshots (
                chain_key TEXT NOT NULL,
                nft_contract TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (chain_key, nft_contract)
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get_fingerprint(
        self, chain_key: str, nft_contract: str
    ) -> Optional[str]:
        row = self._conn.execute(
            """
            SELECT fingerprint FROM public_drop_snapshots
            WHERE chain_key = ? AND nft_contract = ?
            """,
            (chain_key, nft_contract.lower()),
        ).fetchone()
        return str(row["fingerprint"]) if row else None

    def save_fingerprint(
        self,
        chain_key: str,
        nft_contract: str,
        fingerprint: str,
    ) -> bool:
        """回傳 True 表示為新合約或設定有變更。"""
        now = int(time.time())
        prev = self.get_fingerprint(chain_key, nft_contract)
        changed = prev != fingerprint
        self._conn.execute(
            """
            INSERT INTO public_drop_snapshots (
                chain_key, nft_contract, fingerprint, updated_at
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(chain_key, nft_contract) DO UPDATE SET
                fingerprint = excluded.fingerprint,
                updated_at = excluded.updated_at
            """,
            (chain_key, nft_contract.lower(), fingerprint, now),
        )
        self._conn.commit()
        return prev is None or changed

    def count(self, chain_key: Optional[str] = None) -> int:
        if chain_key:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM public_drop_snapshots WHERE chain_key = ?",
                (chain_key,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM public_drop_snapshots"
            ).fetchone()
        return int(row["c"])
