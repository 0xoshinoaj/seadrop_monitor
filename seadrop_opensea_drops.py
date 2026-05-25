"""OpenSea API v2：Drops 列表與單一 drop 詳情。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional

from seadrop_opensea import _get_json

DROP_TYPE_SEADROP_PREFIX = "seadrop"


@dataclass(frozen=True)
class DropSummary:
    collection_slug: str
    collection_name: str
    chain: str
    contract_address: str
    drop_type: str
    is_minting: bool
    image_url: Optional[str]
    opensea_url: Optional[str]


@dataclass(frozen=True)
class DropStage:
    stage_type: str
    label: str
    price_wei: int
    price_text: str
    start_time: str
    end_time: str
    max_per_wallet: Optional[str]


@dataclass(frozen=True)
class DropDetail:
    summary: DropSummary
    stages: List[DropStage]
    total_supply: Optional[int]
    max_supply: Optional[int]


def _parse_drop_summary(item: Dict[str, Any]) -> Optional[DropSummary]:
    slug = str(item.get("collection_slug") or "").strip()
    contract = str(item.get("contract_address") or "").strip().lower()
    if not slug or not contract.startswith("0x"):
        return None
    return DropSummary(
        collection_slug=slug,
        collection_name=str(item.get("collection_name") or slug),
        chain=str(item.get("chain") or ""),
        contract_address=contract,
        drop_type=str(item.get("drop_type") or ""),
        is_minting=bool(item.get("is_minting")),
        image_url=item.get("image_url"),
        opensea_url=item.get("opensea_url"),
    )


def _format_wei_price(wei_raw: Any, *, symbol: str = "ETH") -> str:
    try:
        wei = int(str(wei_raw))
    except (TypeError, ValueError):
        return "—"
    if wei == 0:
        return f"0 {symbol}"
    amount = Decimal(wei) / Decimal(10**18)
    s = format(amount.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s} {symbol}"


def _parse_stages(raw: Any, *, chain: str) -> List[DropStage]:
    if not isinstance(raw, list):
        return []
    symbol = "ETH" if chain == "ethereum" else chain.upper()[:6] or "ETH"
    stages: List[DropStage] = []
    for s in raw:
        if not isinstance(s, dict):
            continue
        stages.append(
            DropStage(
                stage_type=str(s.get("stage_type") or ""),
                label=str(s.get("label") or s.get("stage_type") or "—"),
                price_wei=int(str(s.get("price") or 0)),
                price_text=_format_wei_price(s.get("price"), symbol=symbol),
                start_time=str(s.get("start_time") or "—"),
                end_time=str(s.get("end_time") or "—"),
                max_per_wallet=(
                    str(s["max_per_wallet"])
                    if s.get("max_per_wallet") is not None
                    else None
                ),
            )
        )
    return stages


def fetch_drops_list(
    *,
    drop_type: str = "upcoming",
    limit: int = 50,
    cursor: Optional[str] = None,
) -> tuple[List[DropSummary], Optional[str]]:
    """
    GET /api/v2/drops?type=upcoming|featured|recently_minted
    回傳 (drops, next_cursor)。
    """
    params: Dict[str, Any] = {"type": drop_type, "limit": limit}
    if cursor:
        params["next"] = cursor
    data = _get_json("/drops", params=params)
    if not data:
        return [], None
    items = data.get("drops") or []
    result: List[DropSummary] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        parsed = _parse_drop_summary(item)
        if parsed:
            result.append(parsed)
    nxt = data.get("next")
    return result, str(nxt) if nxt else None


def fetch_all_drops_list(
    *,
    drop_type: str = "upcoming",
    limit: int = 50,
    max_pages: int = 5,
) -> List[DropSummary]:
    """分頁拉滿（預設最多 5 頁）。"""
    all_drops: List[DropSummary] = []
    cursor: Optional[str] = None
    for _ in range(max_pages):
        page, cursor = fetch_drops_list(
            drop_type=drop_type, limit=limit, cursor=cursor
        )
        all_drops.extend(page)
        if not cursor or not page:
            break
    return all_drops


def fetch_drop_detail(slug: str) -> Optional[DropDetail]:
    """GET /api/v2/drops/{collection_slug}"""
    data = _get_json(f"/drops/{slug}")
    if not data:
        return None
    summary = _parse_drop_summary(data)
    if not summary:
        return None
    total_raw = data.get("total_supply")
    max_raw = data.get("max_supply")
    return DropDetail(
        summary=summary,
        stages=_parse_stages(data.get("stages"), chain=summary.chain),
        total_supply=int(total_raw) if total_raw is not None else None,
        max_supply=int(max_raw) if max_raw is not None else None,
    )


def is_seadrop_type(drop_type: str) -> bool:
    return DROP_TYPE_SEADROP_PREFIX in (drop_type or "").lower()
