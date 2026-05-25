"""彙整新 SeaDrop clone 的 OpenSea + 鏈上資訊，供 Discord 通知。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from web3 import Web3

from seadrop_factory import CreateCloneCall
from seadrop_nft_info import fetch_nft_image_url
from seadrop_onchain_config import (
    PublicDropConfig,
    fetch_public_drop,
    format_unix_ts,
    format_wei_price,
    public_drop_status,
)
from seadrop_opensea import fetch_opensea_market, opensea_collection_page_url
from seadrop_opensea_drops import DropDetail, DropStage, fetch_drop_detail


@dataclass(frozen=True)
class UpcomingCloneProfile:
    chain_key: str
    name: str
    symbol: str
    nft_contract: str
    salt: str
    factory_tx_hash: str
    block_number: int
    public_drop: Optional[PublicDropConfig]
    public_status: str
    drop_detail: Optional[DropDetail]
    floor_text: str
    offer_text: str
    opensea_url: Optional[str]
    twitter_url: Optional[str]
    website_url: Optional[str]
    thumbnail_url: Optional[str]
    phases_text: str
    supply_text: str
    public_mint_text: str
    public_time_text: str
    max_wallet_text: str


def _format_stages(stages: List[DropStage], *, limit: int = 8) -> str:
    if not stages:
        return "—"
    lines: List[str] = []
    for st in stages[:limit]:
        cap = f" · 錢包 {st.max_per_wallet}" if st.max_per_wallet else ""
        lines.append(
            f"{st.label}: {st.price_text}{cap}\n"
            f"  {st.start_time} → {st.end_time}"
        )
    if len(stages) > limit:
        lines.append(f"… 另有 {len(stages) - limit} 階段")
    return "\n".join(lines)


def build_upcoming_clone_profile(
    call: CreateCloneCall,
    *,
    chain_key: str,
    w3: Web3,
) -> UpcomingCloneProfile:
    nft = call.nft_contract or ""
    public_drop: Optional[PublicDropConfig] = None
    public_status = "未知"
    if nft:
        try:
            public_drop = fetch_public_drop(w3, nft)
            public_status = public_drop_status(public_drop)
        except Exception:  # noqa: BLE001
            public_status = "讀取失敗"

    drop_detail = fetch_drop_detail_by_contract(chain_key, nft) if nft else None
    floor_text = "—"
    offer_text = "—"
    opensea_url = None
    twitter_url = None
    website_url = None
    thumbnail_url = None

    if nft:
        market = fetch_opensea_market(chain_key, nft)
        floor_text = market.floor_text
        offer_text = market.offer_text
        twitter_url = market.twitter_url
        website_url = market.website_url
        slug = market.collection_slug
        if slug:
            opensea_url = opensea_collection_page_url(slug)
        else:
            opensea_url = f"https://opensea.io/assets/ethereum/{nft}"
        try:
            thumbnail_url = fetch_nft_image_url(w3, nft, total_supply=0)
        except Exception:  # noqa: BLE001
            thumbnail_url = None
        if not thumbnail_url and drop_detail and drop_detail.summary.image_url:
            thumbnail_url = drop_detail.summary.image_url

    supply_text = "—"
    phases_text = "—"
    if drop_detail:
        supply_text = _format_supply(
            drop_detail.total_supply, drop_detail.max_supply
        )
        phases_text = _format_stages(drop_detail.stages)

    public_mint_text = "—"
    public_time_text = "—"
    max_wallet_text = "—"
    if public_drop and public_drop.is_configured():
        public_mint_text = format_wei_price(public_drop.mint_price_wei)
        public_time_text = (
            f"{format_unix_ts(public_drop.start_time)} → "
            f"{format_unix_ts(public_drop.end_time)}"
        )
        max_wallet_text = f"{public_drop.max_total_mintable_by_wallet:,}"

    return UpcomingCloneProfile(
        chain_key=chain_key,
        name=call.name,
        symbol=call.symbol,
        nft_contract=nft,
        salt=call.salt,
        factory_tx_hash=call.tx_hash,
        block_number=call.block_number,
        public_drop=public_drop,
        public_status=public_status,
        drop_detail=drop_detail,
        floor_text=floor_text,
        offer_text=offer_text,
        opensea_url=opensea_url,
        twitter_url=twitter_url,
        website_url=website_url,
        thumbnail_url=thumbnail_url,
        phases_text=phases_text,
        supply_text=supply_text,
        public_mint_text=public_mint_text,
        public_time_text=public_time_text,
        max_wallet_text=max_wallet_text,
    )


def fetch_drop_detail_by_contract(
    chain_key: str, nft_contract: str
) -> Optional[DropDetail]:
    from seadrop_opensea import _resolve_collection_slug

    slug = _resolve_collection_slug(chain_key, nft_contract)
    if not slug:
        return None
    return fetch_drop_detail(slug)


def _format_supply(
    total: Optional[int], maximum: Optional[int]
) -> str:
    if total is None and maximum is None:
        return "—"
    t = f"{total:,}" if total is not None else "?"
    if maximum is not None:
        return f"{t} / {maximum:,}"
    return t
