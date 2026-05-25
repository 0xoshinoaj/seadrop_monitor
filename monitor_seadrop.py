"""
監測 OpenSea SeaDrop：新 NFT 首次 mint + 滾動視窗熱門度 + Discord 通知。
"""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Set, Tuple

from dotenv import load_dotenv
from eth_abi import decode as abi_decode
from web3 import Web3
from web3.types import LogReceipt

from seadrop_constants import (
    DEFAULT_LOG_BLOCK_CHUNK,
    MINT_METHOD_NAMES,
    MINT_METHOD_SELECTORS,
    SEADROP_ADDRESS,
    SEADROP_MINT_TOPIC,
)
from seadrop_holders import fetch_holder_count
from seadrop_discord import (
    DiscordNotifier,
    DiscordRouter,
    format_supply_xy,
    opensea_collection_url,
)
from seadrop_opensea import fetch_opensea_market, opensea_collection_page_url
from seadrop_nft_info import fetch_nft_contract_info, fetch_nft_image_url
from seadrop_clone_scan import scan_factory_once
from seadrop_clone_store import CloneStore
from seadrop_config import load_app_config
from seadrop_store import MintEvent, NftDiscovery, NftStore
from utils.console import print_error, print_success, print_warn
from utils.rpc_profiles import (
    ChainProfile,
    format_explorer_tx,
    get_chain_profile,
    make_web3,
    pick_first_healthy_rpc,
)

DEFAULT_CHAIN_KEYS = ("eth_mainnet",)


@dataclass(frozen=True)
class ScanResult:
    new_nfts: int
    new_mint_events: int
    hot_alerts: int


def _decode_seadrop_mint_log(
    log: LogReceipt,
) -> Tuple[str, str, int, int]:
    topics = log["topics"]
    if len(topics) < 4:
        raise ValueError("SeaDropMint topics 不足")
    nft = Web3.to_checksum_address("0x" + topics[1].hex()[-40:])
    minter = Web3.to_checksum_address("0x" + topics[2].hex()[-40:])
    _payer, quantity, unit_price, _fee_bps, _stage = abi_decode(
        ["address", "uint256", "uint256", "uint256", "uint256"],
        log["data"],
    )
    return nft, minter, int(quantity), int(unit_price)


def _tx_selector_from_input(tx_input) -> Optional[str]:
    data = tx_input or b""
    if isinstance(data, str):
        data = bytes.fromhex(data.removeprefix("0x"))
    if len(data) < 4:
        return None
    return data[:4].hex()


def _fetch_logs_chunked(
    w3: Web3,
    *,
    from_block: int,
    to_block: int,
    chunk_size: int,
) -> List[LogReceipt]:
    logs: List[LogReceipt] = []
    start = from_block
    while start <= to_block:
        end = min(start + chunk_size - 1, to_block)
        batch = w3.eth.get_logs(
            {
                "fromBlock": start,
                "toBlock": end,
                "address": Web3.to_checksum_address(SEADROP_ADDRESS),
                "topics": [SEADROP_MINT_TOPIC],
            }
        )
        logs.extend(batch)
        start = end + 1
    logs.sort(key=lambda x: (int(x["blockNumber"]), int(x["logIndex"])))
    return logs


def _format_native_amount(wei: int, symbol: str) -> str:
    if wei == 0:
        return f"0 {symbol}"
    eth = Decimal(wei) / Decimal(10**18)
    s = format(eth.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s} {symbol}"


def _format_holder_text(count: Optional[int]) -> str:
    if count is None:
        return "未知"
    return f"{count:,}"


def _format_supply_xy(current: Optional[int], maximum: Optional[int]) -> str:
    return format_supply_xy(current, maximum)


def _print_new_nft(
    *,
    chain_key: str,
    profile: ChainProfile,
    discovery: NftDiscovery,
    holder_count: Optional[int],
    explorer_tx: Optional[str],
    window_minutes: int,
    window_tx_count: int,
    window_qty: int,
    window_unique_minters: int,
) -> None:
    name = discovery.name or discovery.nft_contract
    price = _format_native_amount(
        discovery.first_mint_price_wei, profile.native_symbol
    )
    supply = _format_supply_xy(
        discovery.total_supply_at_discovery, discovery.max_supply
    )
    holder_text = _format_holder_text(holder_count)

    print_success(
        f"🆕 [{chain_key}] {name} minted ({discovery.first_method})"
    )
    print(
        f"   合約 {discovery.nft_contract} | 供應 {supply} | "
        f"Holders {holder_text} | 價格 {price} | block {discovery.first_block_number}"
    )
    print(
        f"   近 {window_minutes} 分鐘：{window_tx_count} mints · "
        f"{window_unique_minters} 錢包"
    )
    if explorer_tx:
        print(f"   {explorer_tx}")


def _print_hot_nft(
    *,
    chain_key: str,
    profile: ChainProfile,
    stats,
    holder_count: Optional[int],
    window_minutes: int,
    explorer_tx: Optional[str],
) -> None:
    name = stats.name or stats.nft_contract
    price = _format_native_amount(stats.unit_mint_price_wei, profile.native_symbol)
    supply = _format_supply_xy(stats.total_supply, stats.max_supply)
    holders = _format_holder_text(holder_count)

    print_warn(
        f"🔥 [{chain_key}] {name} 熱門中 "
        f"（{window_minutes} 分鐘內 {stats.tx_count} mints · "
        f"{stats.unique_minters} 錢包）"
    )
    print(
        f"   合約 {stats.nft_contract} | 供應 {supply} | Holders {holders} | 價格 {price}"
    )
    if explorer_tx:
        print(f"   {explorer_tx}")


def process_chain_range(
    w3: Web3,
    *,
    chain_key: str,
    profile: ChainProfile,
    from_block: int,
    to_block: int,
    store: NftStore,
    chunk_size: int,
    known_nfts: Set[str],
    tx_cache: Dict[str, object],
    block_ts_cache: Dict[int, int],
    nft_info_cache: Dict[str, object],
    discord: Optional[DiscordRouter],
    hot_window_seconds: int,
    hot_min_txs: int,
    hot_min_qty: int,
    hot_cooldown_seconds: int,
    blacklisted: Set[str],
) -> ScanResult:
    if from_block > to_block:
        return ScanResult(new_nfts=0, new_mint_events=0, hot_alerts=0)

    logs = _fetch_logs_chunked(
        w3, from_block=from_block, to_block=to_block, chunk_size=chunk_size
    )
    new_nfts = 0
    new_mint_events = 0
    newly_discovered: Set[str] = set()
    window_minutes = max(1, hot_window_seconds // 60)

    for log in logs:
        nft, minter, quantity, unit_price = _decode_seadrop_mint_log(log)
        nft_lower = nft.lower()
        if nft_lower in blacklisted:
            continue

        tx_hash = log["transactionHash"].hex()
        if not tx_hash.startswith("0x"):
            tx_hash = "0x" + tx_hash

        if tx_hash not in tx_cache:
            try:
                tx_cache[tx_hash] = w3.eth.get_transaction(tx_hash)
            except Exception:  # noqa: BLE001
                tx_cache[tx_hash] = None
        tx = tx_cache[tx_hash]
        if tx is None:
            continue

        selector = _tx_selector_from_input(tx.get("input"))
        if selector not in MINT_METHOD_SELECTORS:
            continue

        method = MINT_METHOD_NAMES[selector]
        block_number = int(log["blockNumber"])
        if block_number not in block_ts_cache:
            block = w3.eth.get_block(block_number)
            block_ts_cache[block_number] = int(block["timestamp"])
        block_ts = block_ts_cache[block_number]

        mint_event = MintEvent(
            chain_key=chain_key,
            nft_contract=nft,
            tx_hash=tx_hash,
            log_index=int(log["logIndex"]),
            block_number=block_number,
            block_timestamp=block_ts,
            method=method,
            minter=minter,
            quantity=quantity,
            unit_mint_price_wei=unit_price,
        )
        if store.insert_mint_event(mint_event):
            new_mint_events += 1

        if nft_lower in known_nfts:
            continue

        if nft_lower not in nft_info_cache:
            try:
                nft_info_cache[nft_lower] = fetch_nft_contract_info(w3, nft)
            except Exception:  # noqa: BLE001
                nft_info_cache[nft_lower] = None
        info = nft_info_cache.get(nft_lower)

        discovery = NftDiscovery(
            chain_key=chain_key,
            nft_contract=nft,
            name=info.name if info else None,
            symbol=info.symbol if info else None,
            total_supply_at_discovery=info.total_supply if info else None,
            max_supply=info.max_supply if info else None,
            first_method=method,
            first_mint_price_wei=unit_price,
            first_tx_hash=tx_hash,
            first_block_number=block_number,
            first_block_timestamp=block_ts,
            first_minter=minter,
        )
        if not store.insert_discovery(discovery):
            known_nfts.add(nft_lower)
            continue

        known_nfts.add(nft_lower)
        newly_discovered.add(nft_lower)
        new_nfts += 1

        window = store.get_window_stats(
            chain_key,
            nft,
            window_seconds=hot_window_seconds,
            until=block_ts,
        )
        txn_url = format_explorer_tx(profile, tx_hash)
        price_text = _format_native_amount(
            discovery.first_mint_price_wei, profile.native_symbol
        )
        supply_xy = _format_supply_xy(
            discovery.total_supply_at_discovery, discovery.max_supply
        )
        thumbnail_url = info.image_url if info else None
        holder_count = fetch_holder_count(
            w3,
            nft,
            from_block=block_number,
            to_block=to_block,
            chunk_size=chunk_size,
        )
        holder_text = _format_holder_text(holder_count)
        os_market = fetch_opensea_market(chain_key, nft)
        opensea_url = (
            opensea_collection_page_url(os_market.collection_slug)
            or opensea_collection_url(chain_key, nft)
        )

        _print_new_nft(
            chain_key=chain_key,
            profile=profile,
            discovery=discovery,
            holder_count=holder_count,
            explorer_tx=txn_url,
            window_minutes=window_minutes,
            window_tx_count=window.tx_count,
            window_qty=window.total_quantity,
            window_unique_minters=window.unique_minters,
        )
        print()

        notifier = discord.for_chain(chain_key) if discord else None
        if notifier:
            try:
                notifier.send_new_nft(
                    chain_key=chain_key,
                    native_symbol=profile.native_symbol,
                    discovery=discovery,
                    price_text=price_text,
                    floor_text=os_market.floor_text,
                    offer_text=os_market.offer_text,
                    supply_xy=supply_xy,
                    holder_text=holder_text,
                    txn_url=txn_url,
                    opensea_url=opensea_url,
                    twitter_url=os_market.twitter_url,
                    website_url=os_market.website_url,
                    thumbnail_url=thumbnail_url,
                    window_minutes=window_minutes,
                    window_tx_count=window.tx_count,
                    window_unique_minters=window.unique_minters,
                )
            except Exception as e:  # noqa: BLE001
                print_error(f"Discord 新 NFT 通知失敗: {e}")

    hot_alerts = _check_hot_nfts(
        store=store,
        chain_key=chain_key,
        profile=profile,
        w3=w3,
        discord=discord,
        hot_window_seconds=hot_window_seconds,
        hot_min_txs=hot_min_txs,
        hot_min_qty=hot_min_qty,
        hot_cooldown_seconds=hot_cooldown_seconds,
        skip_contracts=newly_discovered,
    )
    return ScanResult(
        new_nfts=new_nfts,
        new_mint_events=new_mint_events,
        hot_alerts=hot_alerts,
    )


def _check_hot_nfts(
    *,
    store: NftStore,
    chain_key: str,
    profile: ChainProfile,
    w3: Web3,
    discord: Optional[DiscordRouter],
    hot_window_seconds: int,
    hot_min_txs: int,
    hot_min_qty: int,
    hot_cooldown_seconds: int,
    skip_contracts: Optional[Set[str]] = None,
) -> int:
    window_minutes = max(1, hot_window_seconds // 60)
    skip = skip_contracts or set()
    blacklisted = store.blacklisted_contracts(chain_key)
    hot_list = store.get_hot_nfts(
        chain_key,
        window_seconds=hot_window_seconds,
        min_tx_count=hot_min_txs,
        min_total_quantity=hot_min_qty,
    )
    sent = 0
    sent_contracts: Set[str] = set()
    for stats in hot_list:
        contract_lower = stats.nft_contract.lower()
        if contract_lower in skip or contract_lower in blacklisted:
            continue
        if contract_lower in sent_contracts:
            continue
        if not store.try_claim_hot_alert(
            chain_key,
            stats.nft_contract,
            cooldown_seconds=hot_cooldown_seconds,
        ):
            continue
        sent_contracts.add(contract_lower)

        txn_url = format_explorer_tx(profile, stats.first_tx_hash)
        price_text = _format_native_amount(
            stats.unit_mint_price_wei, profile.native_symbol
        )
        total_supply = stats.total_supply
        max_supply = stats.max_supply
        if total_supply is None:
            try:
                onchain = fetch_nft_contract_info(w3, stats.nft_contract)
                total_supply = onchain.total_supply
                if max_supply is None:
                    max_supply = onchain.max_supply
            except Exception:  # noqa: BLE001
                pass
        supply_xy = _format_supply_xy(total_supply, max_supply)
        from_block = stats.first_block_number or stats.latest_block_number or 0
        holder_count = fetch_holder_count(
            w3,
            stats.nft_contract,
            from_block=from_block,
            chunk_size=DEFAULT_LOG_BLOCK_CHUNK,
        )
        holder_text = _format_holder_text(holder_count)
        os_market = fetch_opensea_market(chain_key, stats.nft_contract)
        opensea_url = (
            opensea_collection_page_url(os_market.collection_slug)
            or opensea_collection_url(chain_key, stats.nft_contract)
        )
        thumbnail_url = None
        try:
            thumbnail_url = fetch_nft_image_url(
                w3, stats.nft_contract, total_supply=total_supply
            )
        except Exception:  # noqa: BLE001
            pass

        _print_hot_nft(
            chain_key=chain_key,
            profile=profile,
            stats=stats,
            holder_count=holder_count,
            window_minutes=window_minutes,
            explorer_tx=txn_url,
        )
        print()

        notifier = discord.for_chain(chain_key) if discord else None
        if notifier:
            try:
                notifier.send_hot_nft(
                    chain_key=chain_key,
                    native_symbol=profile.native_symbol,
                    stats=stats,
                    price_text=price_text,
                    floor_text=os_market.floor_text,
                    offer_text=os_market.offer_text,
                    supply_xy=supply_xy,
                    holder_text=holder_text,
                    txn_url=txn_url,
                    opensea_url=opensea_url,
                    twitter_url=os_market.twitter_url,
                    website_url=os_market.website_url,
                    thumbnail_url=thumbnail_url,
                    window_minutes=window_minutes,
                )
            except Exception as e:  # noqa: BLE001
                print_error(f"Discord 熱門通知失敗: {e}")

        sent += 1
    return sent


def scan_chain_once(
    *,
    chain_key: str,
    store: NftStore,
    confirmations: int,
    lookback: int,
    chunk_size: int,
    discord: Optional[DiscordRouter],
    hot_window_seconds: int,
    hot_min_txs: int,
    hot_min_qty: int,
    hot_cooldown_seconds: int,
    rpc_url: Optional[str] = None,
) -> Tuple[ScanResult, int]:
    profile = get_chain_profile(chain_key)
    url = rpc_url or pick_first_healthy_rpc(chain_key)
    w3 = make_web3(url, profile, timeout_seconds=20.0)

    head = int(w3.eth.block_number)
    safe_head = max(0, head - confirmations)
    cursor = store.get_cursor(chain_key)

    if cursor is None:
        from_block = max(0, safe_head - lookback)
        print_warn(
            f"[{chain_key}] 首次執行，從 block {from_block} 掃到 {safe_head} "
            f"（lookback={lookback}）"
        )
    else:
        from_block = cursor + 1

    if from_block > safe_head:
        return ScanResult(0, 0, 0), safe_head

    known_nfts = store.known_nft_contracts(chain_key)
    blacklisted = store.blacklisted_contracts(chain_key)
    result = process_chain_range(
        w3,
        chain_key=chain_key,
        profile=profile,
        from_block=from_block,
        to_block=safe_head,
        store=store,
        chunk_size=chunk_size,
        known_nfts=known_nfts,
        tx_cache={},
        block_ts_cache={},
        nft_info_cache={},
        discord=discord,
        hot_window_seconds=hot_window_seconds,
        hot_min_txs=hot_min_txs,
        hot_min_qty=hot_min_qty,
        hot_cooldown_seconds=hot_cooldown_seconds,
        blacklisted=blacklisted,
    )
    store.set_cursor(chain_key, safe_head)
    return result, safe_head


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    from seadrop_config import DEFAULT_CONFIG_PATH

    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help=argparse.SUPPRESS,
    )
    pre_args, _ = pre.parse_known_args(list(argv) if argv is not None else None)
    cfg = load_app_config(pre_args.config)

    p = argparse.ArgumentParser(description="SeaDrop 新 NFT + 熱門度監測")
    p.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="設定檔路徑（預設 config.toml）",
    )
    p.add_argument(
        "--chains",
        nargs="+",
        default=list(cfg.chains),
        help="監測鏈（預設來自 config.toml [monitor] chains）",
    )
    p.add_argument("--db", default="data/seadrop_mints.db")
    p.add_argument(
        "--poll-interval",
        type=float,
        default=cfg.poll_interval_seconds,
        help="每輪掃描間隔秒數（預設 config.toml）",
    )
    p.add_argument(
        "--confirmations",
        type=int,
        default=cfg.confirmations,
        help="落後最新塊的確認數（預設 config.toml）",
    )
    p.add_argument(
        "--lookback",
        type=int,
        default=cfg.lookback_blocks,
        help="首次執行往回掃描區塊數（預設 config.toml）",
    )
    p.add_argument("--log-chunk", type=int, default=DEFAULT_LOG_BLOCK_CHUNK)
    p.add_argument(
        "--hot-window",
        type=int,
        default=cfg.hot.window_seconds,
        help="熱門統計視窗秒數（預設 config.toml [hot] window_seconds）",
    )
    p.add_argument(
        "--hot-min-txs",
        type=int,
        default=cfg.hot.min_txs,
        help="視窗內至少幾筆 mint tx（預設 config.toml [hot] min_txs）",
    )
    p.add_argument(
        "--hot-min-qty",
        type=int,
        default=cfg.hot.min_qty,
        help="視窗內至少 mint 幾個 NFT，0=不檢查（預設 config.toml）",
    )
    p.add_argument(
        "--hot-cooldown",
        type=int,
        default=cfg.hot.cooldown_seconds,
        help="同合約熱門通知冷卻秒數（預設 config.toml）",
    )
    p.add_argument(
        "--no-discord",
        action="store_true",
        help="不發送 Discord webhook",
    )
    p.add_argument(
        "--no-clone-factory",
        action="store_true",
        help="不掃描 OpenSea createClone factory",
    )
    p.add_argument("--once", action="store_true")
    return p.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    cfg = load_app_config(args.config)
    store = NftStore(args.db)

    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    discord: Optional[DiscordRouter] = None
    if not args.no_discord:
        discord = DiscordRouter(args.chains, default_webhook_url=webhook_url)
        if not discord.configured_chains:
            print_warn("未設定 Discord webhook，僅終端輸出")
            discord = None

    clone_store: Optional[CloneStore] = None
    clone_notifier: Optional[DiscordNotifier] = None
    clone_chain_key = cfg.clone_factory.chain_key
    clone_enabled = cfg.clone_factory.enabled and not args.no_clone_factory
    if clone_enabled:
        clone_store = CloneStore(cfg.clone_factory.db_path)
        if not args.no_discord:
            clone_wh = os.getenv("DISCORD_WEBHOOK_CLONE", "").strip()
            if clone_wh:
                clone_notifier = DiscordNotifier(webhook_url=clone_wh)
            else:
                print_warn(
                    "已啟用 clone factory 監測，但未設定 DISCORD_WEBHOOK_CLONE（僅終端）"
                )

    methods_desc = " ".join(
        f"{name}(0x{sel})" for sel, name in MINT_METHOD_NAMES.items()
    )
    window_min = max(1, args.hot_window // 60)
    print_warn(f"SeaDrop 監測 | {SEADROP_ADDRESS}")
    print_warn(f"方法 {methods_desc}")
    print_warn(
        f"資料庫 {store.db_path} | 輪詢 {args.poll_interval}s | "
        f"已知 NFT {store.count_nfts()} 個"
    )
    print_warn(
        f"熱門：近 {window_min} 分鐘 ≥{args.hot_min_txs} 筆 mint"
        + (f" 且 ≥{args.hot_min_qty} 個" if args.hot_min_qty else "")
        + f" | 冷卻 {args.hot_cooldown}s"
    )
    if discord:
        print_warn(f"Discord webhook：{', '.join(discord.configured_chains)}")
    if clone_enabled:
        print_warn(
            f"Clone factory（{clone_chain_key}）| "
            f"DB {cfg.clone_factory.db_path} | "
            f"webhook {'已設定' if clone_notifier else '未設定'}"
        )
    if not os.getenv("OPENSEA_API_KEY", "").strip():
        print_warn("未設定 OPENSEA_API_KEY，Floor / Offer 將顯示 —")
    for chain_key in args.chains:
        bl_n = store.count_blacklist(chain_key)
        if bl_n:
            print_warn(f"[{chain_key}] 黑名單 {bl_n} 個合約（完全略過）")
    print()

    try:
        while True:
            round_new = 0
            round_mints = 0
            round_hot = 0
            round_clones = 0
            for chain_key in args.chains:
                try:
                    result, head = scan_chain_once(
                        chain_key=chain_key,
                        store=store,
                        confirmations=args.confirmations,
                        lookback=args.lookback,
                        chunk_size=args.log_chunk,
                        discord=discord,
                        hot_window_seconds=args.hot_window,
                        hot_min_txs=args.hot_min_txs,
                        hot_min_qty=args.hot_min_qty,
                        hot_cooldown_seconds=args.hot_cooldown,
                    )
                    round_new += result.new_nfts
                    round_mints += result.new_mint_events
                    round_hot += result.hot_alerts
                    if (
                        result.new_nfts == 0
                        and result.hot_alerts == 0
                        and result.new_mint_events == 0
                    ):
                        known = store.count_nfts(chain_key)
                        print(f"[{chain_key}] 無新事件（block {head}，已知 {known} 個 NFT）")
                except Exception as e:  # noqa: BLE001
                    print_error(f"[{chain_key}] 掃描失敗: {e}")

            if (
                clone_store
                and clone_chain_key in args.chains
            ):
                try:
                    profile = get_chain_profile(clone_chain_key)
                    rpc_url = pick_first_healthy_rpc(clone_chain_key)
                    w3_clone = make_web3(rpc_url, profile, timeout_seconds=20.0)
                    round_clones = scan_factory_once(
                        w3_clone,
                        store=clone_store,
                        chain_key=clone_chain_key,
                        lookback_blocks=cfg.clone_factory.lookback_blocks,
                        clone_notifier=clone_notifier,
                        native_symbol=profile.native_symbol,
                        mint_store=store,
                    )
                except Exception as e:  # noqa: BLE001
                    print_error(f"[clone] 掃描失敗: {e}")

            if round_new or round_mints or round_hot or round_clones:
                print_warn(
                    f"本輪：新 NFT {round_new} | 新 mint 事件 {round_mints} | "
                    f"熱門通知 {round_hot} | 新 clone {round_clones} | "
                    f"累計 NFT {store.count_nfts()}\n"
                )
            elif not args.once:
                print()

            if args.once:
                break
            store.cleanup_old_mint_events(keep_days=7)
            time.sleep(args.poll_interval)
    finally:
        store.close()
        if clone_store is not None:
            clone_store.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
