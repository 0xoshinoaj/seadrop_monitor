"""SeaDrop 新 NFT 合約與 mint 活動紀錄（SQLite）。"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Set


def normalize_contract_address(address: str) -> str:
    addr = address.strip().lower()
    if not addr.startswith("0x") or len(addr) != 42:
        raise ValueError(f"無效的合約地址: {address}")
    return addr


@dataclass(frozen=True)
class NftDiscovery:
    chain_key: str
    nft_contract: str
    name: Optional[str]
    symbol: Optional[str]
    total_supply_at_discovery: Optional[int]
    max_supply: Optional[int]
    first_method: str
    first_mint_price_wei: int
    first_tx_hash: str
    first_block_number: int
    first_block_timestamp: Optional[int]
    first_minter: str


@dataclass(frozen=True)
class MintEvent:
    chain_key: str
    nft_contract: str
    tx_hash: str
    log_index: int
    block_number: int
    block_timestamp: int
    method: str
    minter: str
    quantity: int
    unit_mint_price_wei: int


@dataclass(frozen=True)
class HotNftStats:
    chain_key: str
    nft_contract: str
    name: Optional[str]
    symbol: Optional[str]
    max_supply: Optional[int]
    total_supply: Optional[int]
    unit_mint_price_wei: int
    first_tx_hash: str
    latest_method: Optional[str]
    latest_block_number: Optional[int]
    first_block_number: Optional[int]
    tx_count: int
    total_quantity: int
    unique_minters: int


@dataclass(frozen=True)
class WindowStats:
    tx_count: int
    total_quantity: int
    unique_minters: int


@dataclass(frozen=True)
class BlacklistEntry:
    chain_key: str
    nft_contract: str
    note: Optional[str]
    created_at: int


class NftStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS nft_collections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chain_key TEXT NOT NULL,
                nft_contract TEXT NOT NULL,
                name TEXT,
                symbol TEXT,
                max_supply TEXT,
                first_method TEXT NOT NULL,
                first_mint_price_wei TEXT NOT NULL,
                first_tx_hash TEXT NOT NULL,
                first_block_number INTEGER NOT NULL,
                first_block_timestamp INTEGER,
                first_minter TEXT NOT NULL,
                discovered_at INTEGER NOT NULL,
                UNIQUE(chain_key, nft_contract)
            );

            CREATE INDEX IF NOT EXISTS idx_nft_collections_chain
                ON nft_collections(chain_key);

            CREATE TABLE IF NOT EXISTS mint_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chain_key TEXT NOT NULL,
                nft_contract TEXT NOT NULL,
                tx_hash TEXT NOT NULL,
                log_index INTEGER NOT NULL,
                block_number INTEGER NOT NULL,
                block_timestamp INTEGER NOT NULL,
                method TEXT NOT NULL,
                minter TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_mint_price_wei TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(chain_key, tx_hash, log_index)
            );

            CREATE INDEX IF NOT EXISTS idx_mint_events_nft_time
                ON mint_events(chain_key, nft_contract, block_timestamp DESC);

            CREATE TABLE IF NOT EXISTS hot_alert_cooldown (
                chain_key TEXT NOT NULL,
                nft_contract TEXT NOT NULL,
                alerted_at INTEGER NOT NULL,
                PRIMARY KEY (chain_key, nft_contract)
            );

            CREATE TABLE IF NOT EXISTS chain_cursor (
                chain_key TEXT PRIMARY KEY,
                last_scanned_block INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contract_blacklist (
                chain_key TEXT NOT NULL,
                nft_contract TEXT NOT NULL,
                note TEXT,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (chain_key, nft_contract)
            );
            """
        )
        self._conn.commit()
        self._migrate_from_legacy_mints()

    def _migrate_from_legacy_mints(self) -> None:
        row = self._conn.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='mints'
            """
        ).fetchone()
        if not row:
            return
        self._conn.execute(
            """
            INSERT OR IGNORE INTO nft_collections (
                chain_key, nft_contract, name, symbol, max_supply,
                first_method, first_mint_price_wei, first_tx_hash,
                first_block_number, first_block_timestamp, first_minter,
                discovered_at
            )
            SELECT
                chain_key,
                nft_contract,
                NULL, NULL, NULL,
                method,
                unit_mint_price_wei,
                tx_hash,
                MIN(block_number),
                MIN(block_timestamp),
                MIN(minter),
                MIN(created_at)
            FROM mints
            GROUP BY chain_key, nft_contract
            """
        )
        self._conn.execute(
            """
            INSERT OR IGNORE INTO mint_events (
                chain_key, nft_contract, tx_hash, log_index, block_number,
                block_timestamp, method, minter, quantity, unit_mint_price_wei,
                created_at
            )
            SELECT
                chain_key,
                nft_contract,
                tx_hash,
                log_index,
                block_number,
                COALESCE(block_timestamp, created_at),
                method,
                minter,
                quantity,
                unit_mint_price_wei,
                created_at
            FROM mints
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def known_nft_contracts(self, chain_key: str) -> Set[str]:
        rows = self._conn.execute(
            "SELECT nft_contract FROM nft_collections WHERE chain_key = ?",
            (chain_key,),
        ).fetchall()
        return {r["nft_contract"].lower() for r in rows}

    def get_cursor(self, chain_key: str) -> Optional[int]:
        row = self._conn.execute(
            "SELECT last_scanned_block FROM chain_cursor WHERE chain_key = ?",
            (chain_key,),
        ).fetchone()
        return int(row["last_scanned_block"]) if row else None

    def set_cursor(self, chain_key: str, block_number: int) -> None:
        now = int(time.time())
        self._conn.execute(
            """
            INSERT INTO chain_cursor (chain_key, last_scanned_block, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(chain_key) DO UPDATE SET
                last_scanned_block = excluded.last_scanned_block,
                updated_at = excluded.updated_at
            """,
            (chain_key, block_number, now),
        )
        self._conn.commit()

    def insert_discovery(self, record: NftDiscovery) -> bool:
        now = int(time.time())
        cur = self._conn.execute(
            """
            INSERT OR IGNORE INTO nft_collections (
                chain_key, nft_contract, name, symbol, max_supply,
                first_method, first_mint_price_wei, first_tx_hash,
                first_block_number, first_block_timestamp, first_minter,
                discovered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.chain_key,
                record.nft_contract.lower(),
                record.name,
                record.symbol,
                str(record.max_supply) if record.max_supply is not None else None,
                record.first_method,
                str(record.first_mint_price_wei),
                record.first_tx_hash.lower(),
                record.first_block_number,
                record.first_block_timestamp,
                record.first_minter.lower(),
                now,
            ),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def insert_mint_event(self, event: MintEvent) -> bool:
        now = int(time.time())
        cur = self._conn.execute(
            """
            INSERT OR IGNORE INTO mint_events (
                chain_key, nft_contract, tx_hash, log_index, block_number,
                block_timestamp, method, minter, quantity, unit_mint_price_wei,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.chain_key,
                event.nft_contract.lower(),
                event.tx_hash.lower(),
                event.log_index,
                event.block_number,
                event.block_timestamp,
                event.method,
                event.minter.lower(),
                event.quantity,
                str(event.unit_mint_price_wei),
                now,
            ),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def get_window_stats(
        self,
        chain_key: str,
        nft_contract: str,
        *,
        window_seconds: int,
        now: Optional[int] = None,
        until: Optional[int] = None,
    ) -> WindowStats:
        end = int(until if until is not None else (now or time.time()))
        since = end - window_seconds
        row = self._conn.execute(
            """
            SELECT
                COUNT(*) AS tx_count,
                COALESCE(SUM(quantity), 0) AS total_quantity,
                COUNT(DISTINCT minter) AS unique_minters
            FROM mint_events
            WHERE chain_key = ?
              AND nft_contract = ?
              AND block_timestamp >= ?
              AND block_timestamp <= ?
            """,
            (chain_key, nft_contract.lower(), since, end),
        ).fetchone()
        return WindowStats(
            tx_count=int(row["tx_count"]),
            total_quantity=int(row["total_quantity"]),
            unique_minters=int(row["unique_minters"]),
        )

    def get_latest_tx_hash(
        self,
        chain_key: str,
        nft_contract: str,
        *,
        window_seconds: Optional[int] = None,
        now: Optional[int] = None,
        until: Optional[int] = None,
    ) -> Optional[str]:
        end = int(until if until is not None else (now or time.time()))
        if window_seconds is not None:
            since = end - window_seconds
            row = self._conn.execute(
                """
                SELECT tx_hash FROM mint_events
                WHERE chain_key = ? AND nft_contract = ?
                  AND block_timestamp >= ? AND block_timestamp <= ?
                ORDER BY block_timestamp DESC, id DESC
                LIMIT 1
                """,
                (chain_key, nft_contract.lower(), since, end),
            ).fetchone()
        else:
            row = self._conn.execute(
                """
                SELECT tx_hash FROM mint_events
                WHERE chain_key = ? AND nft_contract = ?
                ORDER BY block_timestamp DESC, id DESC
                LIMIT 1
                """,
                (chain_key, nft_contract.lower()),
            ).fetchone()
        return row["tx_hash"] if row else None

    def get_hot_nfts(
        self,
        chain_key: str,
        *,
        window_seconds: int,
        min_tx_count: int,
        min_total_quantity: int = 0,
        now: Optional[int] = None,
    ) -> List[HotNftStats]:
        ts = int(now or time.time())
        since = ts - window_seconds
        rows = self._conn.execute(
            """
            SELECT
                me.nft_contract,
                COUNT(*) AS tx_count,
                COALESCE(SUM(me.quantity), 0) AS total_quantity,
                COUNT(DISTINCT me.minter) AS unique_minters,
                MAX(me.unit_mint_price_wei) AS unit_mint_price_wei,
                (
                    SELECT tx_hash FROM mint_events me2
                    WHERE me2.chain_key = me.chain_key
                      AND me2.nft_contract = me.nft_contract
                      AND me2.block_timestamp >= ?
                    ORDER BY me2.block_timestamp DESC, me2.id DESC
                    LIMIT 1
                ) AS latest_tx_hash,
                (
                    SELECT method FROM mint_events me3
                    WHERE me3.chain_key = me.chain_key
                      AND me3.nft_contract = me.nft_contract
                      AND me3.block_timestamp >= ?
                    ORDER BY me3.block_timestamp DESC, me3.id DESC
                    LIMIT 1
                ) AS latest_method,
                (
                    SELECT block_number FROM mint_events me4
                    WHERE me4.chain_key = me.chain_key
                      AND me4.nft_contract = me.nft_contract
                      AND me4.block_timestamp >= ?
                    ORDER BY me4.block_timestamp DESC, me4.id DESC
                    LIMIT 1
                ) AS latest_block_number,
                nc.name,
                nc.symbol,
                nc.max_supply,
                nc.first_block_number
            FROM mint_events me
            LEFT JOIN nft_collections nc
              ON nc.chain_key = me.chain_key
             AND nc.nft_contract = me.nft_contract
            WHERE me.chain_key = ?
              AND me.block_timestamp >= ?
              AND me.nft_contract NOT IN (
                  SELECT nft_contract FROM contract_blacklist
                  WHERE chain_key = me.chain_key
              )
            GROUP BY me.nft_contract
            HAVING tx_count >= ?
               AND total_quantity >= ?
            ORDER BY tx_count DESC, total_quantity DESC
            """,
            (since, since, since, chain_key, since, min_tx_count, min_total_quantity),
        ).fetchall()

        result: List[HotNftStats] = []
        for row in rows:
            max_supply_raw = row["max_supply"]
            max_supply = int(max_supply_raw) if max_supply_raw else None
            result.append(
                HotNftStats(
                    chain_key=chain_key,
                    nft_contract=row["nft_contract"],
                    name=row["name"],
                    symbol=row["symbol"],
                    max_supply=max_supply,
                    total_supply=None,
                    unit_mint_price_wei=int(row["unit_mint_price_wei"]),
                    first_tx_hash=row["latest_tx_hash"],
                    latest_method=row["latest_method"],
                    latest_block_number=int(row["latest_block_number"])
                    if row["latest_block_number"] is not None
                    else None,
                    first_block_number=int(row["first_block_number"])
                    if row["first_block_number"] is not None
                    else None,
                    tx_count=int(row["tx_count"]),
                    total_quantity=int(row["total_quantity"]),
                    unique_minters=int(row["unique_minters"]),
                )
            )
        return result

    def try_claim_hot_alert(
        self,
        chain_key: str,
        nft_contract: str,
        *,
        cooldown_seconds: int,
        now: Optional[int] = None,
    ) -> bool:
        """
        原子佔位熱門通知額度；成功才應發送 Discord。
        先寫入冷卻再發送，避免重複通知或雙進程各發一次。
        """
        ts = int(now or time.time())
        addr = nft_contract.lower()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                """
                SELECT alerted_at FROM hot_alert_cooldown
                WHERE chain_key = ? AND nft_contract = ?
                """,
                (chain_key, addr),
            ).fetchone()
            if row and ts - int(row["alerted_at"]) < cooldown_seconds:
                self._conn.rollback()
                return False
            self._conn.execute(
                """
                INSERT INTO hot_alert_cooldown (chain_key, nft_contract, alerted_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chain_key, nft_contract) DO UPDATE SET
                    alerted_at = excluded.alerted_at
                """,
                (chain_key, addr, ts),
            )
            self._conn.commit()
            return True
        except Exception:
            self._conn.rollback()
            raise

    def count_nfts(self, chain_key: Optional[str] = None) -> int:
        if chain_key:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM nft_collections WHERE chain_key = ?",
                (chain_key,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM nft_collections"
            ).fetchone()
        return int(row["c"])

    def blacklisted_contracts(self, chain_key: str) -> Set[str]:
        rows = self._conn.execute(
            """
            SELECT nft_contract FROM contract_blacklist
            WHERE chain_key = ?
            """,
            (chain_key,),
        ).fetchall()
        return {r["nft_contract"].lower() for r in rows}

    def is_blacklisted(self, chain_key: str, nft_contract: str) -> bool:
        return nft_contract.lower() in self.blacklisted_contracts(chain_key)

    def clear_mint_events_for_contract(
        self, chain_key: str, nft_contract: str
    ) -> int:
        cur = self._conn.execute(
            """
            DELETE FROM mint_events
            WHERE chain_key = ? AND nft_contract = ?
            """,
            (chain_key, nft_contract.lower()),
        )
        self._conn.commit()
        return cur.rowcount

    def add_blacklist(
        self,
        chain_key: str,
        nft_contract: str,
        *,
        note: Optional[str] = None,
    ) -> bool:
        now = int(time.time())
        cur = self._conn.execute(
            """
            INSERT INTO contract_blacklist (chain_key, nft_contract, note, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chain_key, nft_contract) DO UPDATE SET
                note = excluded.note,
                created_at = excluded.created_at
            """,
            (chain_key, nft_contract.lower(), note, now),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def remove_blacklist(self, chain_key: str, nft_contract: str) -> bool:
        cur = self._conn.execute(
            """
            DELETE FROM contract_blacklist
            WHERE chain_key = ? AND nft_contract = ?
            """,
            (chain_key, nft_contract.lower()),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def list_blacklist(
        self, chain_key: Optional[str] = None
    ) -> List[BlacklistEntry]:
        if chain_key:
            rows = self._conn.execute(
                """
                SELECT chain_key, nft_contract, note, created_at
                FROM contract_blacklist
                WHERE chain_key = ?
                ORDER BY created_at DESC
                """,
                (chain_key,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT chain_key, nft_contract, note, created_at
                FROM contract_blacklist
                ORDER BY chain_key, created_at DESC
                """
            ).fetchall()
        return [
            BlacklistEntry(
                chain_key=row["chain_key"],
                nft_contract=row["nft_contract"],
                note=row["note"],
                created_at=int(row["created_at"]),
            )
            for row in rows
        ]

    def count_blacklist(self, chain_key: Optional[str] = None) -> int:
        if chain_key:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM contract_blacklist WHERE chain_key = ?",
                (chain_key,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM contract_blacklist"
            ).fetchone()
        return int(row["c"])

    def cleanup_old_mint_events(self, *, keep_days: int = 7) -> int:
        cutoff = int(time.time()) - keep_days * 86400
        cur = self._conn.execute(
            "DELETE FROM mint_events WHERE block_timestamp < ?",
            (cutoff,),
        )
        self._conn.commit()
        return cur.rowcount
