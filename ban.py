#!/usr/bin/env python3
"""將 NFT 合約加入黑名單；監測程式會完全略過（不記錄、不推熱門）。"""

from __future__ import annotations

import argparse
import sys

from seadrop_store import NftStore, normalize_contract_address

DEFAULT_DB = "data/seadrop_mints.db"
DEFAULT_CHAIN = "eth_mainnet"


def _read_contract_arg(raw: str | None) -> str:
    if raw and raw.strip():
        return raw.strip()
    try:
        entered = input("請輸入 NFT 合約地址 (0x…): ").strip()
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        raise SystemExit(130) from None
    if not entered:
        print("錯誤: 未輸入合約地址", file=sys.stderr)
        raise SystemExit(1)
    return entered


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="封鎖 NFT 合約（與 monitor 共用 SQLite，可背景執行時單獨使用）",
    )
    p.add_argument(
        "contract",
        nargs="?",
        help="NFT 合約地址 0x…（省略則執行後互動輸入）",
    )
    p.add_argument("--db", default=DEFAULT_DB, help="資料庫路徑")
    p.add_argument(
        "--chain",
        default=DEFAULT_CHAIN,
        help="鏈 key（預設 eth_mainnet）",
    )
    args = p.parse_args(argv)

    try:
        contract = normalize_contract_address(_read_contract_arg(args.contract))
    except ValueError as e:
        print(f"錯誤: {e}", file=sys.stderr)
        return 1

    store = NftStore(args.db)
    try:
        store.add_blacklist(args.chain, contract, note="ban.py")
        cleared = store.clear_mint_events_for_contract(args.chain, contract)
        print(
            f"已封鎖 [{args.chain}] {contract}\n"
            f"監測將略過此合約（不記錄 mint、不推 🆕/🔥）。"
        )
        if cleared:
            print(f"已清除 {cleared} 筆舊 mint 紀錄，避免仍觸發熱門統計。")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
