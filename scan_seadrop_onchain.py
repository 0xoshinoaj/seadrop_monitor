#!/usr/bin/env python3
"""
第二步：從鏈上讀取 SeaDrop 公售設定（mint 前）。

- eth_call getPublicDrop(nftContract)
- 掃描 PublicDropUpdated 事件（發現新合約／設定變更）
- 可從 upcoming_drops.db 或 mint 資料庫帶入合約列表
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path
from typing import Iterable, List, Optional, Set

from dotenv import load_dotenv
from web3 import Web3

from seadrop_constants import DEFAULT_LOG_BLOCK_CHUNK
from seadrop_onchain_config import (
    PublicDropConfig,
    decode_public_drop_updated_log,
    fetch_public_drop,
    fetch_public_drop_updated_logs,
    format_unix_ts,
    format_wei_price,
    public_drop_status,
)
from seadrop_onchain_store import OnchainConfigStore
from utils.console import print_error, print_success, print_warn
from utils.rpc_profiles import (
    format_explorer_address,
    get_chain_profile,
    make_web3,
    pick_first_healthy_rpc,
)

DEFAULT_DB = "data/seadrop_onchain.db"
DEFAULT_UPCOMING_DB = "data/upcoming_drops.db"
DEFAULT_MINTS_DB = "data/seadrop_mints.db"


def _load_contracts_from_db(
    db_path: Path, *, table: str, column: str
) -> Set[str]:
    if not db_path.is_file():
        return set()
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL"
        ).fetchall()
        return {str(r[0]).lower() for r in rows if r[0]}
    except sqlite3.Error:
        return set()
    finally:
        conn.close()


def _collect_contracts(args: argparse.Namespace) -> Set[str]:
    contracts: Set[str] = set()
    for raw in args.contract or []:
        addr = raw.strip().lower()
        if addr.startswith("0x") and len(addr) == 42:
            contracts.add(addr)
    if args.from_upcoming_db:
        contracts |= _load_contracts_from_db(
            Path(args.upcoming_db), table="seen_drops", column="contract_address"
        )
    if args.from_mints_db:
        contracts |= _load_contracts_from_db(
            Path(args.mints_db), table="nft_collections", column="nft_contract"
        )
    return contracts


def _print_public_drop(
    cfg: PublicDropConfig,
    *,
    chain_key: str,
    profile_name: str,
    source: str,
    block_number: Optional[int] = None,
    tx_hash: Optional[str] = None,
) -> None:
    status = public_drop_status(cfg)
    print_success(f"⛓️ [{chain_key}] {status} — {source}")
    explorer = format_explorer_address(
        get_chain_profile(chain_key), cfg.nft_contract
    )
    print(f"   NFT 合約 `{cfg.nft_contract}`")
    if explorer:
        print(f"   {explorer}")
    print(f"   公售價 {format_wei_price(cfg.mint_price_wei)}")
    print(
        f"   時間 {format_unix_ts(cfg.start_time)} → {format_unix_ts(cfg.end_time)}"
    )
    print(
        f"   每錢包上限 {cfg.max_total_mintable_by_wallet:,} · "
        f"feeBps {cfg.fee_bps} · restrictFee {cfg.restrict_fee_recipients}"
    )
    if block_number is not None:
        print(f"   事件 block {block_number}")
    if tx_hash:
        print(f"   tx {tx_hash}")
    print()


def _process_config(
    *,
    w3: Web3,
    store: OnchainConfigStore,
    chain_key: str,
    profile_name: str,
    nft_contract: str,
    source: str,
    only_new: bool,
    include_unconfigured: bool,
    block_number: Optional[int] = None,
    tx_hash: Optional[str] = None,
) -> bool:
    try:
        cfg = fetch_public_drop(w3, nft_contract)
    except Exception as e:  # noqa: BLE001
        print_error(f"讀取失敗 `{nft_contract}`: {e}")
        return False

    if not cfg.is_configured():
        if include_unconfigured:
            print_warn(f"⛓️ `{nft_contract}` — 鏈上尚未設定 PublicDrop（全為 0）")
            print()
        return False

    if only_new and not store.save_fingerprint(
        chain_key, nft_contract, cfg.fingerprint
    ):
        return False

    if not only_new:
        store.save_fingerprint(chain_key, nft_contract, cfg.fingerprint)

    _print_public_drop(
        cfg,
        chain_key=chain_key,
        profile_name=profile_name,
        source=source,
        block_number=block_number,
        tx_hash=tx_hash,
    )
    return True


def scan_once(
    *,
    w3: Web3,
    store: OnchainConfigStore,
    chain_key: str,
    profile_name: str,
    contracts: Set[str],
    from_block: int,
    to_block: int,
    chunk_size: int,
    scan_events: bool,
    only_new: bool,
    include_unconfigured: bool,
) -> int:
    printed = 0

    if scan_events:
        logs = fetch_public_drop_updated_logs(
            w3, from_block=from_block, to_block=to_block, chunk_size=chunk_size
        )
        print_warn(
            f"PublicDropUpdated 事件：block {from_block}～{to_block} 共 {len(logs)} 筆"
        )
        for log in logs:
            try:
                cfg = decode_public_drop_updated_log(log)
            except Exception as e:  # noqa: BLE001
                print_error(f"解碼事件失敗: {e}")
                continue
            contracts.add(cfg.nft_contract)
            tx_hash = log["transactionHash"].hex()
            if not tx_hash.startswith("0x"):
                tx_hash = "0x" + tx_hash
            if _process_config(
                w3=w3,
                store=store,
                chain_key=chain_key,
                profile_name=profile_name,
                nft_contract=cfg.nft_contract,
                source="PublicDropUpdated 事件",
                only_new=only_new,
                include_unconfigured=include_unconfigured,
                block_number=int(log["blockNumber"]),
                tx_hash=tx_hash,
            ):
                printed += 1

    if not contracts:
        print_warn("沒有要查詢的合約（請 --contract 或 --from-upcoming-db）")
        return printed

    print_warn(f"getPublicDrop 查詢 {len(contracts)} 個合約…")
    for nft in sorted(contracts):
        if _process_config(
            w3=w3,
            store=store,
            chain_key=chain_key,
            profile_name=profile_name,
            nft_contract=nft,
            source="getPublicDrop",
            only_new=only_new,
            include_unconfigured=include_unconfigured,
        ):
            printed += 1

    if printed == 0:
        print(f"  無新設定變更（已記錄 {store.count(chain_key)} 個合約）\n")
    return printed


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="鏈上 SeaDrop 公售設定（第二步）",
    )
    p.add_argument("--chain", default="eth_mainnet", help="rpc.toml 鏈 key")
    p.add_argument("--db", default=DEFAULT_DB, help="設定快照 DB")
    p.add_argument(
        "--contract",
        action="append",
        default=[],
        help="NFT 合約 0x…（可重複指定）",
    )
    p.add_argument(
        "--from-upcoming-db",
        action="store_true",
        help=f"併入 {DEFAULT_UPCOMING_DB} 的 seen_drops",
    )
    p.add_argument("--upcoming-db", default=DEFAULT_UPCOMING_DB)
    p.add_argument(
        "--from-mints-db",
        action="store_true",
        help=f"併入 {DEFAULT_MINTS_DB} 的 nft_collections",
    )
    p.add_argument("--mints-db", default=DEFAULT_MINTS_DB)
    p.add_argument(
        "--lookback",
        type=int,
        default=5000,
        help="掃描事件的區塊範圍（僅 --scan-events）",
    )
    p.add_argument("--log-chunk", type=int, default=DEFAULT_LOG_BLOCK_CHUNK)
    p.add_argument(
        "--scan-events",
        action="store_true",
        help="掃 PublicDropUpdated 事件（並加入合約列表）",
    )
    p.add_argument(
        "--no-events",
        action="store_true",
        help="不掃事件，只對指定合約 getPublicDrop",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="印出所有合約（含已記錄過的；預設只印新變更）",
    )
    p.add_argument(
        "--include-unconfigured",
        action="store_true",
        help="也顯示鏈上 PublicDrop 全 0 的合約",
    )
    p.add_argument("--poll-interval", type=float, default=180.0)
    p.add_argument("--once", action="store_true")
    return p.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    scan_events = args.scan_events or not args.no_events

    if not args.contract and not args.from_upcoming_db and not args.from_mints_db:
        # 預設：用第一步 upcoming DB + 掃事件
        args.from_upcoming_db = True
        if not args.no_events:
            scan_events = True

    profile = get_chain_profile(args.chain)
    url = pick_first_healthy_rpc(args.chain)
    w3 = make_web3(url, profile, timeout_seconds=20.0)
    store = OnchainConfigStore(args.db)

    try:
        head = int(w3.eth.block_number)
        from_block = max(0, head - args.lookback)
        contracts = _collect_contracts(args)

        print_warn(
            f"SeaDrop 鏈上設定 | {args.chain} | head {head} | "
            f"合約來源 {len(contracts)} 個 | DB {store.db_path}"
        )
        if scan_events:
            print_warn(f"事件掃描 block {from_block}～{head}")
        print()

        only_new = not args.all

        while True:
            scan_once(
                w3=w3,
                store=store,
                chain_key=args.chain,
                profile_name=profile.name,
                contracts=set(contracts),
                from_block=from_block,
                to_block=head,
                chunk_size=args.log_chunk,
                scan_events=scan_events,
                only_new=only_new,
                include_unconfigured=args.include_unconfigured,
            )
            if args.once:
                break
            head = int(w3.eth.block_number)
            from_block = max(0, head - args.lookback)
            contracts = _collect_contracts(args)
            time.sleep(args.poll_interval)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
