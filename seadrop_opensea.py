"""OpenSea API：floor price 與 collection best offer。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

import requests

OPENSEA_API_BASE = "https://api.opensea.io/api/v2"
OPENSEA_CHAIN_SLUG: Dict[str, str] = {
    "eth_mainnet": "ethereum",
    "base_mainnet": "base",
    "op_mainnet": "optimism",
    "polygon_mainnet": "matic",
    "bsc_mainnet": "bsc",
}

_UNKNOWN = "—"


@dataclass(frozen=True)
class OpenSeaMarket:
    floor_text: str
    offer_text: str
    collection_slug: Optional[str] = None
    twitter_url: Optional[str] = None
    website_url: Optional[str] = None


def _api_headers() -> Dict[str, str]:
    headers = {"Accept": "application/json"}
    key = os.getenv("OPENSEA_API_KEY", "").strip()
    if key:
        headers["X-API-KEY"] = key
    return headers


def _get_json(path: str, *, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    try:
        resp = requests.get(
            f"{OPENSEA_API_BASE}{path}",
            headers=_api_headers(),
            params=params,
            timeout=12.0,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _format_price_value(value: Any, currency: str, decimals: int = 18) -> Optional[str]:
    if value is None:
        return None
    sym = (currency or "ETH").strip() or "ETH"
    try:
        raw = Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None
    # OpenSea stats 的 floor_price 常為已換算的小數；offers 多為 wei 字串
    if raw > Decimal(10**12):
        amount = raw / Decimal(10**decimals)
    else:
        amount = raw
    s = format(amount.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s} {sym}"


def _price_from_offer_obj(price: Any) -> Optional[str]:
    if not isinstance(price, dict):
        return None
    currency = str(price.get("currency") or price.get("symbol") or "ETH")
    decimals = int(price.get("decimals", 18))
    if "value" in price:
        return _format_price_value(price.get("value"), currency, decimals)
    current = price.get("current")
    if isinstance(current, dict):
        return _format_price_value(
            current.get("value"), str(current.get("currency") or currency), decimals
        )
    return None


def _normalize_http_url(raw: str) -> Optional[str]:
    url = str(raw).strip()
    if not url:
        return None
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return f"https://{url}"


def _twitter_url_from_username(username: str) -> Optional[str]:
    handle = str(username).strip().lstrip("@")
    if not handle:
        return None
    return f"https://x.com/{handle}"


@lru_cache(maxsize=512)
def _fetch_collection_social(slug: str) -> Tuple[Optional[str], Optional[str]]:
    """從 OpenSea collection 讀取 Twitter 與官網。"""
    data = _get_json(f"/collections/{slug}")
    if not data:
        return None, None
    twitter_raw = data.get("twitter_username")
    twitter_url = (
        _twitter_url_from_username(str(twitter_raw)) if twitter_raw else None
    )
    website_raw = data.get("project_url") or data.get("wiki_url")
    website_url = (
        _normalize_http_url(str(website_raw)) if website_raw else None
    )
    return twitter_url, website_url


@lru_cache(maxsize=512)
def _resolve_collection_slug(chain_key: str, nft_contract: str) -> Optional[str]:
    chain = OPENSEA_CHAIN_SLUG.get(chain_key)
    if not chain:
        return None
    addr = nft_contract.lower()
    data = _get_json(f"/chain/{chain}/contract/{addr}")
    if not data:
        return None
    collection = data.get("collection")
    if isinstance(collection, str) and collection.strip():
        return collection.strip()
    if isinstance(collection, dict):
        slug = collection.get("slug") or collection.get("collection")
        if slug:
            return str(slug).strip()
    slug = data.get("collection_slug")
    return str(slug).strip() if slug else None


def _fetch_floor_from_stats(slug: str) -> Optional[str]:
    data = _get_json(f"/collections/{slug}/stats")
    if not data:
        return None
    total = data.get("total") or data.get("stats", {}).get("total") or {}
    if not isinstance(total, dict):
        total = data
    floor = total.get("floor_price")
    if floor is None:
        return None
    symbol = str(total.get("floor_price_symbol") or "ETH")
    return _format_price_value(floor, symbol, 18)


def _fetch_floor_from_listings(slug: str) -> Optional[str]:
    data = _get_json(f"/listings/collection/{slug}/all", params={"limit": 50})
    if not data:
        return None
    listings = data.get("listings") or data.get("orders") or []
    best: Optional[Tuple[Decimal, str, int]] = None
    for item in listings:
        if not isinstance(item, dict):
            continue
        price = item.get("price")
        if not isinstance(price, dict) or "value" not in price:
            continue
        try:
            val = Decimal(str(price["value"]))
            cur = str(price.get("currency", "ETH"))
            dec = int(price.get("decimals", 18))
            if best is None or val < best[0]:
                best = (val, cur, dec)
        except Exception:  # noqa: BLE001
            continue
    if best:
        return _format_price_value(best[0], best[1], best[2])
    return None


def _format_aggregate_price(offer_price: Any) -> Optional[str]:
    """OpenSea offer_aggregates 的 offer_price（已是 token_unit 小數，非 wei）。"""
    if not isinstance(offer_price, dict):
        return None
    unit = offer_price.get("token_unit")
    if unit is None:
        return None
    sym = str(offer_price.get("symbol") or "WETH").strip() or "WETH"
    try:
        amount = Decimal(str(unit))
    except Exception:  # noqa: BLE001
        return None
    s = format(amount.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s} {sym}"


def _fetch_best_offer_from_aggregates(slug: str) -> Optional[str]:
    """
    與 OpenSea 網頁「Top offer」一致：取 offer_aggregates 最高價格 bucket。
    勿用 raw offers 的 max(wei)，否則會抓到與 UI 不符的大額掛單。
    """
    data = _get_json(f"/collections/{slug}/offer_aggregates")
    if not data:
        return None
    aggregates = data.get("offer_aggregates") or []
    best_unit: Optional[Decimal] = None
    best_text: Optional[str] = None
    for agg in aggregates:
        if not isinstance(agg, dict):
            continue
        text = _format_aggregate_price(agg.get("offer_price"))
        if not text:
            continue
        unit = (agg.get("offer_price") or {}).get("token_unit")
        try:
            val = Decimal(str(unit))
        except Exception:  # noqa: BLE001
            continue
        if best_unit is None or val > best_unit:
            best_unit = val
            best_text = text
    return best_text


def _fetch_best_offer_fallback(slug: str) -> Optional[str]:
    """aggregates 無資料時的後備：collection criteria offers 最高單價。"""
    data = _get_json(f"/offers/collection/{slug}", params={"limit": 100})
    if not data:
        return None
    offers = data.get("offers") or []
    best_val: Optional[Decimal] = None
    best_text: Optional[str] = None
    for item in offers:
        if not isinstance(item, dict):
            continue
        if str(item.get("status", "ACTIVE")).upper() != "ACTIVE":
            continue
        criteria = item.get("criteria")
        if isinstance(criteria, dict) and criteria.get("traits"):
            continue
        price = item.get("price")
        if not isinstance(price, dict):
            continue
        try:
            val = Decimal(str(price.get("value", 0)))
        except Exception:  # noqa: BLE001
            continue
        text = _price_from_offer_obj(price)
        if text and (best_val is None or val > best_val):
            best_val = val
            best_text = text
    return best_text


def fetch_opensea_market(chain_key: str, nft_contract: str) -> OpenSeaMarket:
    """
    取得 OpenSea floor 與 collection 最高 offer。
    需設定環境變數 OPENSEA_API_KEY（OpenSea v2 必填）。
    """
    if not os.getenv("OPENSEA_API_KEY", "").strip():
        return OpenSeaMarket(floor_text=_UNKNOWN, offer_text=_UNKNOWN)

    slug = _resolve_collection_slug(chain_key, nft_contract)
    if not slug:
        return OpenSeaMarket(floor_text=_UNKNOWN, offer_text=_UNKNOWN)

    floor = _fetch_floor_from_stats(slug)
    if not floor:
        floor = _fetch_floor_from_listings(slug)

    offer = _fetch_best_offer_from_aggregates(slug)
    if not offer:
        offer = _fetch_best_offer_fallback(slug)

    twitter_url, website_url = _fetch_collection_social(slug)

    return OpenSeaMarket(
        floor_text=floor or _UNKNOWN,
        offer_text=offer or _UNKNOWN,
        collection_slug=slug,
        twitter_url=twitter_url,
        website_url=website_url,
    )


def opensea_collection_page_url(collection_slug: Optional[str]) -> Optional[str]:
    if not collection_slug:
        return None
    return f"https://opensea.io/collection/{collection_slug}"
