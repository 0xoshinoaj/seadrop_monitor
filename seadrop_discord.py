"""Discord Webhook 通知（支援各鏈獨立 webhook）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

from seadrop_store import HotNftStats, NftDiscovery

CHAIN_DISCORD_LABELS: Dict[str, str] = {
    "eth_mainnet": "ETH",
    "base_mainnet": "Base",
    "op_mainnet": "OP",
    "polygon_mainnet": "Polygon",
    "bsc_mainnet": "BNB",
}

_CHAIN_WEBHOOK_ENV_KEYS: Dict[str, List[str]] = {
    "eth_mainnet": ["DISCORD_WEBHOOK_ETH_MAINNET", "DISCORD_WEBHOOK_ETH"],
    "base_mainnet": ["DISCORD_WEBHOOK_BASE_MAINNET", "DISCORD_WEBHOOK_BASE"],
    "op_mainnet": ["DISCORD_WEBHOOK_OP_MAINNET", "DISCORD_WEBHOOK_OP"],
    "polygon_mainnet": [
        "DISCORD_WEBHOOK_POLYGON_MAINNET",
        "DISCORD_WEBHOOK_POLYGON",
    ],
    "bsc_mainnet": ["DISCORD_WEBHOOK_BSC_MAINNET", "DISCORD_WEBHOOK_BSC"],
}

COLOR_NEW_NFT = 0x57F287
COLOR_HOT_NFT = 0xFEE75C
COLOR_UPCOMING_CLONE = 0x5865F2
_FIELD_NAME_BLANK = "\u200b"
_PRICE_UNKNOWN = "—"
_INDICATOR_GT_MINT = " ✅"
_INDICATOR_LT_MINT = " ❌"

# OpenSea offer 常為 WETH；與鏈上原生幣視為等價比較（1:1）
_CURRENCY_GROUPS: Tuple[Set[str], ...] = (
    {"ETH", "WETH"},
    {"BNB", "WBNB", "WETH"},
    {"POL", "MATIC", "WMATIC", "WETH"},
)


def chain_discord_label(chain_key: str, native_symbol: str = "ETH") -> str:
    return CHAIN_DISCORD_LABELS.get(chain_key, native_symbol)


def format_supply_xy(
    current: Optional[int],
    maximum: Optional[int],
) -> str:
    cur = f"{current:,}" if current is not None else "?"
    if maximum is not None:
        return f"{cur} / {maximum:,}"
    return cur


def _comparable_currencies(native_symbol: str) -> Set[str]:
    sym = native_symbol.strip().upper()
    for group in _CURRENCY_GROUPS:
        if sym in group:
            return group
    return {sym}


def _parse_amount_currency(text: str) -> Optional[Tuple[Decimal, str]]:
    raw = text.strip()
    if not raw or raw == _PRICE_UNKNOWN:
        return None
    parts = raw.split()
    if len(parts) < 2:
        return None
    try:
        amount = Decimal(parts[0])
    except Exception:  # noqa: BLE001
        return None
    return amount, parts[-1].upper()


def _mint_compare_indicator(
    market_price_text: str,
    mint_price_wei: int,
    native_symbol: str,
) -> str:
    """高於 mint → ✅；低於 mint → ❌；相等或無法比較則不加符號。"""
    parsed = _parse_amount_currency(market_price_text)
    if not parsed:
        return ""
    amount, currency = parsed
    if currency not in _comparable_currencies(native_symbol):
        return ""
    mint_amount = Decimal(mint_price_wei) / Decimal(10**18)
    if amount > mint_amount:
        return _INDICATOR_GT_MINT
    if amount < mint_amount:
        return _INDICATOR_LT_MINT
    return ""


def _price_field_name(
    label: str,
    price_text: str,
    mint_price_wei: int,
    native_symbol: str,
) -> str:
    return f"{label}{_mint_compare_indicator(price_text, mint_price_wei, native_symbol)}"


def _code_value(text: str) -> str:
    """Discord inline code，與 description 合約地址相同的框線感。"""
    s = str(text).strip() or "—"
    if "`" in s:
        s = s.replace("`", "'")
    return f"`{s}`"


def _format_link_row(
    *,
    txn_url: Optional[str] = None,
    opensea_url: Optional[str] = None,
    twitter_url: Optional[str] = None,
    website_url: Optional[str] = None,
) -> Optional[str]:
    parts: List[str] = []
    if txn_url:
        parts.append(f"[TXN]({txn_url})")
    if opensea_url:
        parts.append(f"[OpenSea頁面]({opensea_url})")
    if twitter_url:
        parts.append(f"[Twitter]({twitter_url})")
    if website_url:
        parts.append(f"[網站]({website_url})")
    if not parts:
        return None
    return "\u3000/\u3000".join(parts)


def _build_mint_embed(
    *,
    title_icon: str,
    name: str,
    chain_label: str,
    method: str,
    price_text: str,
    floor_text: str,
    offer_text: str,
    mint_price_wei: int,
    native_symbol: str,
    supply_xy: str,
    holder_text: str,
    nft_contract: str,
    window_minutes: int,
    window_tx_count: int,
    window_unique_minters: int,
    txn_url: Optional[str],
    opensea_url: Optional[str],
    twitter_url: Optional[str],
    website_url: Optional[str],
    thumbnail_url: Optional[str],
    color: int,
) -> Dict[str, Any]:
    fields: List[Dict[str, Any]] = [
        {"name": "Method", "value": _code_value(method), "inline": True},
        {"name": "Supply", "value": _code_value(supply_xy), "inline": True},
        {"name": "Holders", "value": _code_value(holder_text), "inline": True},
        {"name": "Price", "value": _code_value(price_text), "inline": True},
        {"name": "Floor", "value": _code_value(floor_text), "inline": True},
        {
            "name": _price_field_name("Offer", offer_text, mint_price_wei, native_symbol),
            "value": _code_value(offer_text),
            "inline": True,
        },
        {
            "name": f"近 {window_minutes} 分鐘",
            "value": f"{window_tx_count} mints · {window_unique_minters} 錢包",
            "inline": False,
        },
    ]
    link_row = _format_link_row(
        txn_url=txn_url,
        opensea_url=opensea_url,
        twitter_url=twitter_url,
        website_url=website_url,
    )
    if link_row:
        fields.append({"name": _FIELD_NAME_BLANK, "value": link_row, "inline": False})

    embed: Dict[str, Any] = {
        "title": f"{title_icon} {name} ({chain_label})",
        "description": f"`{nft_contract}`",
        "color": color,
        "fields": fields,
    }
    if thumbnail_url and thumbnail_url.startswith("https://"):
        embed["thumbnail"] = {"url": thumbnail_url}
    return embed


@dataclass(frozen=True)
class DiscordNotifier:
    webhook_url: str
    timeout_seconds: float = 10.0

    def send_new_nft(
        self,
        *,
        chain_key: str,
        native_symbol: str,
        discovery: NftDiscovery,
        price_text: str,
        floor_text: str,
        offer_text: str,
        supply_xy: str,
        holder_text: str,
        txn_url: Optional[str],
        opensea_url: Optional[str],
        twitter_url: Optional[str],
        website_url: Optional[str],
        thumbnail_url: Optional[str],
        window_minutes: int,
        window_tx_count: int,
        window_unique_minters: int,
    ) -> None:
        name = discovery.name or discovery.nft_contract
        chain_label = chain_discord_label(chain_key, native_symbol)
        embed = _build_mint_embed(
            title_icon="🆕",
            name=name,
            chain_label=chain_label,
            method=discovery.first_method,
            price_text=price_text,
            floor_text=floor_text,
            offer_text=offer_text,
            mint_price_wei=discovery.first_mint_price_wei,
            native_symbol=native_symbol,
            supply_xy=supply_xy,
            holder_text=holder_text,
            nft_contract=discovery.nft_contract,
            window_minutes=window_minutes,
            window_tx_count=window_tx_count,
            window_unique_minters=window_unique_minters,
            txn_url=txn_url,
            opensea_url=opensea_url,
            twitter_url=twitter_url,
            website_url=website_url,
            thumbnail_url=thumbnail_url,
            color=COLOR_NEW_NFT,
        )
        self._post({"embeds": [embed]})

    def send_hot_nft(
        self,
        *,
        chain_key: str,
        native_symbol: str,
        stats: HotNftStats,
        price_text: str,
        floor_text: str,
        offer_text: str,
        supply_xy: str,
        holder_text: str,
        txn_url: Optional[str],
        opensea_url: Optional[str],
        twitter_url: Optional[str],
        website_url: Optional[str],
        thumbnail_url: Optional[str],
        window_minutes: int,
    ) -> None:
        name = stats.name or stats.nft_contract
        chain_label = chain_discord_label(chain_key, native_symbol)
        embed = _build_mint_embed(
            title_icon="🔥",
            name=name,
            chain_label=chain_label,
            method=stats.latest_method or "—",
            price_text=price_text,
            floor_text=floor_text,
            offer_text=offer_text,
            mint_price_wei=stats.unit_mint_price_wei,
            native_symbol=native_symbol,
            supply_xy=supply_xy,
            holder_text=holder_text,
            nft_contract=stats.nft_contract,
            window_minutes=window_minutes,
            window_tx_count=stats.tx_count,
            window_unique_minters=stats.unique_minters,
            txn_url=txn_url,
            opensea_url=opensea_url,
            twitter_url=twitter_url,
            website_url=website_url,
            thumbnail_url=thumbnail_url,
            color=COLOR_HOT_NFT,
        )
        self._post({"embeds": [embed]})

    def send_upcoming_clone(
        self,
        *,
        chain_key: str,
        native_symbol: str,
        name: str,
        symbol: str,
        nft_contract: str,
        public_status: str,
        public_mint_text: str,
        public_time_text: str,
        max_wallet_text: str,
        supply_text: str,
        phases_text: str,
        floor_text: str,
        offer_text: str,
        mint_price_wei: int,
        block_number: int,
        txn_url: Optional[str],
        opensea_url: Optional[str],
        twitter_url: Optional[str],
        website_url: Optional[str],
        thumbnail_url: Optional[str],
    ) -> None:
        chain_label = chain_discord_label(chain_key, native_symbol)
        fields: List[Dict[str, Any]] = [
            {"name": "狀態", "value": _code_value(public_status), "inline": True},
            {"name": "Symbol", "value": _code_value(symbol), "inline": True},
            {"name": "Block", "value": _code_value(str(block_number)), "inline": True},
            {"name": "公售價", "value": _code_value(public_mint_text), "inline": True},
            {"name": "Max/Wallet", "value": _code_value(max_wallet_text), "inline": True},
            {"name": "Supply", "value": _code_value(supply_text), "inline": True},
            {
                "name": "公售時間",
                "value": _code_value(public_time_text),
                "inline": False,
            },
            {"name": "Floor", "value": _code_value(floor_text), "inline": True},
            {
                "name": _price_field_name(
                    "Offer", offer_text, mint_price_wei, native_symbol
                ),
                "value": _code_value(offer_text),
                "inline": True,
            },
        ]
        phases = (phases_text or "—").strip()
        if len(phases) > 1020:
            phases = phases[:1017] + "…"
        fields.append({"name": "Phases", "value": phases, "inline": False})
        link_row = _format_link_row(
            txn_url=txn_url,
            opensea_url=opensea_url,
            twitter_url=twitter_url,
            website_url=website_url,
        )
        if link_row:
            fields.append({"name": _FIELD_NAME_BLANK, "value": link_row, "inline": False})
        embed: Dict[str, Any] = {
            "title": f"📋 {name} ({chain_label})",
            "description": f"`{nft_contract}`",
            "color": COLOR_UPCOMING_CLONE,
            "fields": fields,
        }
        if thumbnail_url and thumbnail_url.startswith("https://"):
            embed["thumbnail"] = {"url": thumbnail_url}
        self._post({"embeds": [embed]})

    def _post(self, payload: Dict[str, Any]) -> None:
        resp = requests.post(
            self.webhook_url,
            json=payload,
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()


class DiscordRouter:
    """依鏈選擇 webhook；未設定則 fallback 至 DISCORD_WEBHOOK_URL。"""

    def __init__(
        self,
        chain_keys: List[str],
        *,
        default_webhook_url: str = "",
    ) -> None:
        self._notifiers: Dict[str, DiscordNotifier] = {}
        default = default_webhook_url.strip()
        for chain_key in chain_keys:
            url = _resolve_chain_webhook_url(chain_key, default)
            if url:
                self._notifiers[chain_key] = DiscordNotifier(webhook_url=url)

    def for_chain(self, chain_key: str) -> Optional[DiscordNotifier]:
        return self._notifiers.get(chain_key)

    @property
    def configured_chains(self) -> List[str]:
        return list(self._notifiers.keys())


def _resolve_chain_webhook_url(chain_key: str, default_url: str) -> str:
    for env_key in _CHAIN_WEBHOOK_ENV_KEYS.get(chain_key, []):
        val = os.getenv(env_key, "").strip()
        if val:
            return val
    generic = os.getenv(f"DISCORD_WEBHOOK_{chain_key.upper()}", "").strip()
    if generic:
        return generic
    return default_url


def opensea_collection_url(chain_key: str, nft_contract: str) -> Optional[str]:
    from seadrop_opensea import OPENSEA_CHAIN_SLUG

    slug = OPENSEA_CHAIN_SLUG.get(chain_key)
    if not slug:
        return None
    return f"https://opensea.io/assets/{slug}/{nft_contract}"
