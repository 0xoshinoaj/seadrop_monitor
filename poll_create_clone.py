#!/usr/bin/env python3
"""
監聽 OpenSea SeaDrop Clone Factory 的 createClone。

createClone calldata 只有 name / symbol / salt；價格與開賣時間需查新 NFT 合約（SeaDrop getPublicDrop）。
"""

from __future__ import annotations

import argparse
import time
from typing import Iterable, Optional, Set

from dotenv import load_dotenv

from seadrop_clone_store import CloneStore
from seadrop_factory import (
    SEADROP_CLONE_FACTORY,
    CreateCloneCall,
    is_create_clone_tx,
    parse_create_clone_tx,
)
from seadrop_onchain_config import (
    fetch_public_drop,
    format_unix_ts,
    format_wei_price,
    public_drop_status,
)
from utils.console import print_error, print_success, print_warn
from utils.rpc_profiles import (
    format_explorer_address,
    format_explorer_tx,
    get_chain_profile,
    make_web3,
    pick_first_healthy_rpc,
)

DEFAULT_DB = "data/create_clone.db"
DEFAULT_CHAIN = "eth_mainnet"


def _tx_input_bytes(raw) -> bytes:
    if isinstance(raw, str):
        return bytes.fromhex(raw.strip().removeprefix("0x"))
    return raw


def _print_clone_discovery(
    call: CreateCloneCall,
    *,
    chain_key: str,
    profile,
    with_onchain: bool,
    w3,
) -> None:
    print_success(
        f"🏭 新 SeaDrop clone | {call.name} ({call.symbol}) | block {call.block_number}"
    )
    print(f"   salt `{call.salt}`")
    if call.nft_contract:
        print(f"   NFT 合約 `{call.nft_contract}`")
        explorer = format_explorer_address(profile, call.nft_contract)
        if explorer:
            print(f"   {explorer}")
    else:
        print_warn("   無法從 receipt 解析 NFT 合約地址")

    tx_url = format_explorer_tx(profile, call.tx_hash)
    if tx_url:
        print(f"   factory tx {tx_url}")

    if with_onchain and call.nft_contract and w3 is not None:
        try:
            cfg = fetch_public_drop(w3, call.nft_contract)
            if cfg.is_configured():
                print(
                    f"   鏈上 PublicDrop [{public_drop_status(cfg)}] "
                    f"{format_wei_price(cfg.mint_price_wei)} · "
                    f"{format_unix_ts(cfg.start_time)} → {format_unix_ts(cfg.end_time)}"
                )
            else:
                print_warn(
                    "   鏈上 PublicDrop 尚未設定（可能尚未 Multi Configure）"
                )
        except Exception as e:  # noqa: BLE001
            print_error(f"   getPublicDrop 失敗: {e}")
    print()


def scan_block_range(
    w3,
    *,
    store: CloneStore,
    chain_key: str,
    profile,
    from_block: int,
    to_block: int,
    with_onchain: bool,
) -> int:
    factory = SEADROP_CLONE_FACTORY.lower()
    found = 0
    for block_number in range(from_block, to_block + 1):
        try:
            block = w3.eth.get_block(block_number, full_transactions=True)
        except Exception as e:  # noqa: BLE001
            print_error(f"讀取 block {block_number} 失敗: {e}")
            continue
        for tx in block["transactions"]:
            to_addr = tx.get("to")
            if not to_addr or str(to_addr).lower() != factory:
                continue
            inp = _tx_input_bytes(tx["input"])
            if not is_create_clone_tx(inp):
                continue
            tx_hash = tx["hash"].hex()
            if not tx_hash.startswith("0x"):
                tx_hash = "0x" + tx_hash
            try:
                receipt = w3.eth.get_transaction_receipt(tx_hash)
            except Exception as e:  # noqa: BLE001
                print_error(f"receipt 失敗 {tx_hash}: {e}")
                receipt = None
            call = parse_create_clone_tx(
                tx_input=inp,
                tx_hash=tx_hash,
                block_number=block_number,
                receipt=receipt,
            )
            if not call.nft_contract:
                continue
            if store.is_seen(call.nft_contract):
                continue
            if not store.mark_seen(
                nft_contract=call.nft_contract,
                name=call.name,
                symbol=call.symbol,
                salt=call.salt,
                tx_hash=call.tx_hash,
                block_number=call.block_number,
            ):
                continue
            _print_clone_discovery(
                call, chain_key=chain_key, profile=profile, with_onchain=with_onchain, w3=w3
            )
            found += 1
    return found


def decode_tx_only(w3, tx_hash: str, *, chain_key: str, with_onchain: bool) -> int:
    profile = get_chain_profile(chain_key)
    tx = w3.eth.get_transaction(tx_hash)
    inp = _tx_input_bytes(tx["input"])
    if not is_create_clone_tx(inp):
        print_error("此交易不是 createClone")
        return 1
    receipt = w3.eth.get_transaction_receipt(tx_hash)
    call = parse_create_clone_tx(
        tx_input=inp,
        tx_hash=tx_hash,
        block_number=int(tx["blockNumber"]),
        receipt=receipt,
    )
    _print_clone_discovery(
        call, chain_key=chain_key, profile=profile, with_onchain=with_onchain, w3=w3
    )
    return 0


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="監聽 OpenSea createClone factory")
    p.add_argument("--chain", default=DEFAULT_CHAIN)
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--lookback", type=int, default=3000, help="首次掃描往回區塊數")
    p.add_argument("--poll-interval", type=float, default=12.0)
    p.add_argument("--once", action="store_true")
    p.add_argument(
        "--no-onchain",
        action="store_true",
        help="不查 getPublicDrop（僅印 calldata）",
    )
    p.add_argument(
        "--tx",
        default="",
        help="解碼單筆 createClone 交易 hash",
    )
    return p.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    profile = get_chain_profile(args.chain)
    w3 = make_web3(pick_first_healthy_rpc(args.chain), profile, timeout_seconds=20.0)

    if args.tx:
        return decode_tx_only(
            w3, args.tx.strip(), chain_key=args.chain, with_onchain=not args.no_onchain
        )

    store = CloneStore(args.db)
    try:
        head = int(w3.eth.block_number)
        cursor = store.get_cursor()
        if cursor is None:
            from_block = max(0, head - args.lookback)
            print_warn(
                f"首次掃描 factory {SEADROP_CLONE_FACTORY} | block {from_block}～{head}"
            )
        else:
            from_block = cursor + 1
        print_warn(
            f"createClone 監聽 | {args.chain} | head {head} | DB {store.db_path}"
        )
        print()

        while True:
            safe_head = int(w3.eth.block_number)
            if from_block <= safe_head:
                n = scan_block_range(
                    w3,
                    store=store,
                    chain_key=args.chain,
                    profile=profile,
                    from_block=from_block,
                    to_block=safe_head,
                    with_onchain=not args.no_onchain,
                )
                if n == 0:
                    print(f"  block {safe_head} 無新 clone\n")
                store.set_cursor(safe_head)
                from_block = safe_head + 1
            if args.once:
                break
            time.sleep(args.poll_interval)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
