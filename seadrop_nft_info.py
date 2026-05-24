"""從鏈上讀取 SeaDrop NFT 合約基本資訊與縮圖。"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests
from web3 import Web3

_ERC721_READ_ABI = [
    {
        "inputs": [],
        "name": "name",
        "outputs": [{"type": "string"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "symbol",
        "outputs": [{"type": "string"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "maxSupply",
        "outputs": [{"type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "totalSupply",
        "outputs": [{"type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [{"name": "tokenId", "type": "uint256"}],
        "name": "tokenURI",
        "outputs": [{"type": "string"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "contractURI",
        "outputs": [{"type": "string"}],
        "stateMutability": "view",
        "type": "function",
    },
]

_METADATA_TIMEOUT = 8.0
_DATA_URI_RE = re.compile(r"^data:application/json;(?:charset=utf-8;)?base64,", re.I)


@dataclass(frozen=True)
class NftContractInfo:
    name: Optional[str]
    symbol: Optional[str]
    total_supply: Optional[int]
    max_supply: Optional[int]
    image_url: Optional[str]


def _safe_call(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


def normalize_media_url(raw: str) -> Optional[str]:
    """將 ipfs / arweave 等 URI 轉成 Discord 可用的 https URL。"""
    url = raw.strip()
    if not url:
        return None
    if url.startswith("ipfs://"):
        return f"https://ipfs.io/ipfs/{url[7:]}"
    if url.startswith("ipfs/"):
        return f"https://ipfs.io/{url}"
    if url.startswith("ar://"):
        return f"https://arweave.net/{url[5:]}"
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return None


def _load_metadata(uri: str) -> Optional[Dict[str, Any]]:
    if _DATA_URI_RE.match(uri):
        try:
            b64 = uri.split(",", 1)[1]
            return json.loads(base64.b64decode(b64).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None

    fetch_url = normalize_media_url(uri)
    if not fetch_url:
        return None
    try:
        resp = requests.get(fetch_url, timeout=_METADATA_TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except Exception:  # noqa: BLE001
        return None


def _image_from_metadata(meta: Dict[str, Any]) -> Optional[str]:
    for key in ("image", "image_url", "imageUrl"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return normalize_media_url(val.strip())
    return None


def _token_ids_to_try(total_supply: Optional[int]) -> List[int]:
    ids: List[int] = []
    if total_supply and total_supply > 0:
        ids.append(int(total_supply))
    for tid in (1, 0):
        if tid not in ids:
            ids.append(tid)
    return ids


def fetch_nft_image_url(
    w3: Web3,
    nft_contract: str,
    *,
    total_supply: Optional[int] = None,
) -> Optional[str]:
    """
    從 contractURI 或 tokenURI metadata 取得縮圖 URL。
    鏈上通常只存 metadata URI，需再 fetch JSON 裡的 image 欄位。
    """
    c = w3.eth.contract(
        address=Web3.to_checksum_address(nft_contract),
        abi=_ERC721_READ_ABI,
    )

    contract_uri = _safe_call(lambda: c.functions.contractURI().call())
    if contract_uri:
        meta = _load_metadata(contract_uri)
        if meta:
            img = _image_from_metadata(meta)
            if img:
                return img

    for token_id in _token_ids_to_try(total_supply):
        token_uri = _safe_call(
            lambda tid=token_id: c.functions.tokenURI(tid).call()
        )
        if not token_uri:
            continue
        meta = _load_metadata(token_uri)
        if not meta:
            continue
        img = _image_from_metadata(meta)
        if img:
            return img
    return None


def fetch_nft_contract_info(w3: Web3, nft_contract: str) -> NftContractInfo:
    """讀取 name / symbol / totalSupply / maxSupply / 縮圖。"""
    c = w3.eth.contract(
        address=Web3.to_checksum_address(nft_contract),
        abi=_ERC721_READ_ABI,
    )
    name = _safe_call(lambda: c.functions.name().call())
    symbol = _safe_call(lambda: c.functions.symbol().call())
    total_supply = _safe_call(lambda: int(c.functions.totalSupply().call()))
    max_supply = _safe_call(lambda: int(c.functions.maxSupply().call()))
    image_url = fetch_nft_image_url(
        w3, nft_contract, total_supply=total_supply
    )
    return NftContractInfo(
        name=name,
        symbol=symbol,
        total_supply=total_supply,
        max_supply=max_supply,
        image_url=image_url,
    )
