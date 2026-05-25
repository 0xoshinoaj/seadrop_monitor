#!/usr/bin/env python3
"""
輪詢 OpenSea Drops API（mint 前預告）。

第一步：用 type=upcoming 發現即將／已上架的 SeaDrop，並拉單筆詳情（階段、價格、時間）。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Iterable, List, Optional, Set

from dotenv import load_dotenv

from seadrop_drop_poll_store import DropPollStore
from seadrop_opensea_drops import (
    DropDetail,
    DropSummary,
    fetch_all_drops_list,
    fetch_drop_detail,
    is_seadrop_type,
)
from utils.console import print_error, print_success, print_warn

DEFAULT_DB = "data/upcoming_drops.db"
DEFAULT_CHAINS = frozenset({"ethereum"})
DEFAULT_POLL_SECONDS = 120.0


def _format_supply(total: Optional[int], maximum: Optional[int]) -> str:
    t = f"{total:,}" if total is not None else "?"
    if maximum is not None:
        return f"{t} / {maximum:,}"
    return t


def _print_drop_detail(detail: DropDetail, *, list_type: str) -> None:
    s = detail.summary
    minting = "進行中" if s.is_minting else "未開 mint"
    print_success(
        f"📅 [{list_type}] {s.collection_name} ({s.chain}) — {minting}"
    )
    print(f"   合約 `{s.contract_address}`")
    print(f"   類型 {s.drop_type} | 供應 {_format_supply(detail.total_supply, detail.max_supply)}")
    if s.opensea_url:
        print(f"   {s.opensea_url}")
    if detail.stages:
        print("   階段：")
        for st in detail.stages:
            cap = f" · 每錢包 {st.max_per_wallet}" if st.max_per_wallet else ""
            print(
                f"     · {st.label} ({st.stage_type}) "
                f"{st.price_text}{cap}"
            )
            print(f"       {st.start_time} → {st.end_time}")
    else:
        print_warn("   （無 stages 詳情）")
    print()


def _filter_summaries(
    drops: List[DropSummary],
    *,
    chains: Set[str],
    seadrop_only: bool,
) -> List[DropSummary]:
    out: List[DropSummary] = []
    for d in drops:
        if chains and d.chain not in chains:
            continue
        if seadrop_only and not is_seadrop_type(d.drop_type):
            continue
        out.append(d)
    return out


def poll_once(
    *,
    store: DropPollStore,
    list_type: str,
    chains: Set[str],
    seadrop_only: bool,
    limit: int,
    max_pages: int,
    fetch_detail: bool,
    show_known: bool,
) -> int:
    if not os.getenv("OPENSEA_API_KEY", "").strip():
        print_error("請在 .env 設定 OPENSEA_API_KEY")
        return 0

    raw = fetch_all_drops_list(
        drop_type=list_type, limit=limit, max_pages=max_pages
    )
    drops = _filter_summaries(raw, chains=chains, seadrop_only=seadrop_only)
    print_warn(
        f"OpenSea drops type={list_type}：API {len(raw)} 筆 → "
        f"篩選後 {len(drops)} 筆（鏈 {', '.join(sorted(chains)) or '全部'}）"
    )

    new_count = 0
    for summary in drops:
        if store.is_seen(summary.collection_slug):
            if show_known:
                print(
                    f"  已知 {summary.collection_slug} "
                    f"`{summary.contract_address}`"
                )
            continue

        if not store.mark_seen(
            summary.collection_slug,
            summary.contract_address,
            summary.chain,
        ):
            continue

        new_count += 1
        if fetch_detail:
            detail = fetch_drop_detail(summary.collection_slug)
            if detail:
                _print_drop_detail(detail, list_type=list_type)
            else:
                print_warn(
                    f"無法取得詳情 {summary.collection_slug}，僅列表資料"
                )
                print(f"   `{summary.contract_address}` | {summary.opensea_url}")
                print()
        else:
            print_success(
                f"📅 新 drop [{list_type}] {summary.collection_name} "
                f"({summary.chain})"
            )
            print(f"   `{summary.contract_address}` | {summary.opensea_url}")
            print()

    if new_count == 0:
        print(f"  無新 drop（已記錄 {store.count_seen()} 個）\n")
    return new_count


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="輪詢 OpenSea upcoming drops（mint 前發現）",
    )
    p.add_argument(
        "--type",
        default="upcoming",
        choices=("upcoming", "featured", "recently_minted"),
        help="OpenSea drops 列表類型（預設 upcoming）",
    )
    p.add_argument(
        "--chains",
        nargs="+",
        default=["ethereum"],
        help="只顯示這些鏈（OpenSea 鏈名，如 ethereum base）",
    )
    p.add_argument("--db", default=DEFAULT_DB, help="去重資料庫")
    p.add_argument("--limit", type=int, default=50, help="每頁筆數")
    p.add_argument("--max-pages", type=int, default=3, help="最多翻幾頁")
    p.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_SECONDS,
        help="輪詢間隔秒數",
    )
    p.add_argument("--once", action="store_true", help="只跑一輪")
    p.add_argument(
        "--no-detail",
        action="store_true",
        help="不呼叫 /drops/{slug} 詳情（較省 API）",
    )
    p.add_argument(
        "--all-drop-types",
        action="store_true",
        help="不限制 SeaDrop 類型",
    )
    p.add_argument(
        "--show-known",
        action="store_true",
        help="列出本輪已見過的 slug",
    )
    p.add_argument(
        "--list-seen",
        action="store_true",
        help="顯示資料庫最近見過的 drop 後結束",
    )
    return p.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    store = DropPollStore(args.db)

    try:
        if args.list_seen:
            rows = store.list_recent(limit=30)
            if not rows:
                print_warn("尚無紀錄")
                return 0
            print_success(f"最近見過 {len(rows)} 筆（最多 30）：")
            for r in rows:
                ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.first_seen_at))
                print(
                    f"  [{ts}] {r.collection_slug} "
                    f"({r.chain}) `{r.contract_address}`"
                )
            return 0

        chains = {c.strip().lower() for c in args.chains if c.strip()}
        seadrop_only = not args.all_drop_types
        fetch_detail = not args.no_detail

        print_warn(
            f"Drop 輪詢 | type={args.type} | DB {store.db_path} | "
            f"間隔 {args.poll_interval}s"
        )
        print()

        while True:
            poll_once(
                store=store,
                list_type=args.type,
                chains=chains,
                seadrop_only=seadrop_only,
                limit=args.limit,
                max_pages=args.max_pages,
                fetch_detail=fetch_detail,
                show_known=args.show_known,
            )
            if args.once:
                break
            time.sleep(args.poll_interval)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
