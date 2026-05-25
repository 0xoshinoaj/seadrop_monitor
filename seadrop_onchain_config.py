"""SeaDrop 鏈上公售設定：getPublicDrop 與 PublicDropUpdated 事件。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable, List, Optional, Set, Tuple

from eth_abi import decode as abi_decode
from eth_abi import encode as abi_encode
from web3 import Web3
from web3.types import LogReceipt

from seadrop_constants import DEFAULT_LOG_BLOCK_CHUNK, SEADROP_ADDRESS

# PublicDropUpdated(address indexed nftContract, (uint80,uint48,uint48,uint40,uint16,bool))
PUBLIC_DROP_UPDATED_TOPIC = (
    "0xb7d97109fe0b80a5a6dfcb750427be8cd44cf2d70e948f5383a496fdee589cd0"
)
_GET_PUBLIC_DROP_SELECTOR = Web3.keccak(text="getPublicDrop(address)")[:4]
_PUBLIC_DROP_TYPES = ["uint80", "uint48", "uint48", "uint40", "uint16", "bool"]


@dataclass(frozen=True)
class PublicDropConfig:
    nft_contract: str
    mint_price_wei: int
    start_time: int
    end_time: int
    max_total_mintable_by_wallet: int
    fee_bps: int
    restrict_fee_recipients: bool

    @property
    def fingerprint(self) -> str:
        return (
            f"{self.mint_price_wei}:{self.start_time}:{self.end_time}:"
            f"{self.max_total_mintable_by_wallet}:{self.fee_bps}:"
            f"{int(self.restrict_fee_recipients)}"
        )

    def is_configured(self) -> bool:
        return (
            self.start_time > 0
            or self.end_time > 0
            or self.mint_price_wei > 0
        )


def _decode_public_drop_fields(
    fields: Tuple[int, int, int, int, int, bool],
    *,
    nft_contract: str,
) -> PublicDropConfig:
    return PublicDropConfig(
        nft_contract=nft_contract.lower(),
        mint_price_wei=int(fields[0]),
        start_time=int(fields[1]),
        end_time=int(fields[2]),
        max_total_mintable_by_wallet=int(fields[3]),
        fee_bps=int(fields[4]),
        restrict_fee_recipients=bool(fields[5]),
    )


def fetch_public_drop(w3: Web3, nft_contract: str) -> PublicDropConfig:
    """eth_call SeaDrop.getPublicDrop(nftContract)。"""
    addr = Web3.to_checksum_address(nft_contract)
    calldata = _GET_PUBLIC_DROP_SELECTOR + abi_encode(["address"], [addr])
    raw = w3.eth.call(
        {
            "to": Web3.to_checksum_address(SEADROP_ADDRESS),
            "data": calldata,
        }
    )
    fields = abi_decode(_PUBLIC_DROP_TYPES, raw)
    return _decode_public_drop_fields(fields, nft_contract=addr)


def decode_public_drop_updated_log(log: LogReceipt) -> PublicDropConfig:
    topics = log["topics"]
    if len(topics) < 2:
        raise ValueError("PublicDropUpdated topics 不足")
    nft = Web3.to_checksum_address("0x" + topics[1].hex()[-40:])
    fields = abi_decode(_PUBLIC_DROP_TYPES, log["data"])
    return _decode_public_drop_fields(fields, nft_contract=nft)


def fetch_public_drop_updated_logs(
    w3: Web3,
    *,
    from_block: int,
    to_block: int,
    chunk_size: int = DEFAULT_LOG_BLOCK_CHUNK,
) -> List[LogReceipt]:
    logs: List[LogReceipt] = []
    start = from_block
    sea = Web3.to_checksum_address(SEADROP_ADDRESS)
    while start <= to_block:
        end = min(start + chunk_size - 1, to_block)
        batch = w3.eth.get_logs(
            {
                "fromBlock": start,
                "toBlock": end,
                "address": sea,
                "topics": [PUBLIC_DROP_UPDATED_TOPIC],
            }
        )
        logs.extend(batch)
        start = end + 1
    logs.sort(key=lambda x: (int(x["blockNumber"]), int(x["logIndex"])))
    return logs


def format_wei_price(wei: int, *, symbol: str = "ETH") -> str:
    if wei == 0:
        return f"0 {symbol}"
    amount = Decimal(wei) / Decimal(10**18)
    s = format(amount.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s} {symbol}"


def format_unix_ts(ts: int) -> str:
    if ts <= 0:
        return "—"
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def public_drop_status(cfg: PublicDropConfig, *, now: Optional[int] = None) -> str:
    if not cfg.is_configured():
        return "未設定公售"
    ts = int(now or time.time())
    if ts < cfg.start_time:
        return "尚未開賣"
    if cfg.end_time > 0 and ts >= cfg.end_time:
        return "公售已結束"
    if cfg.start_time > 0 and ts >= cfg.start_time:
        return "公售進行中／可 mint"
    return "已設定（時間待確認）"
