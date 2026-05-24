"""從 ERC721 Transfer 事件計算持有人數。"""

from __future__ import annotations

from collections import defaultdict
from typing import DefaultDict, Optional

from web3 import Web3

from seadrop_constants import DEFAULT_LOG_BLOCK_CHUNK

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
TRANSFER_TOPIC = "0x" + Web3.keccak(text="Transfer(address,address,uint256)").hex()

_HOLDER_COUNT_ABI = [
    {
        "inputs": [],
        "name": "holderCount",
        "outputs": [{"type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
]


def _topic_address(topic) -> str:
    return Web3.to_checksum_address("0x" + topic.hex()[-40:])


def _try_view_holder_count(w3: Web3, nft_contract: str) -> Optional[int]:
    c = w3.eth.contract(
        address=Web3.to_checksum_address(nft_contract),
        abi=_HOLDER_COUNT_ABI,
    )
    try:
        return int(c.functions.holderCount().call())
    except Exception:  # noqa: BLE001
        return None


def _fetch_transfer_logs(
    w3: Web3,
    nft_contract: str,
    *,
    from_block: int,
    to_block: int,
    chunk_size: int,
) -> list:
    logs = []
    start = from_block
    contract = Web3.to_checksum_address(nft_contract)
    while start <= to_block:
        end = min(start + chunk_size - 1, to_block)
        batch = w3.eth.get_logs(
            {
                "fromBlock": start,
                "toBlock": end,
                "address": contract,
                "topics": [TRANSFER_TOPIC],
            }
        )
        logs.extend(batch)
        start = end + 1
    return logs


def count_holders_from_transfers(
    w3: Web3,
    nft_contract: str,
    *,
    from_block: int,
    to_block: int,
    chunk_size: int = DEFAULT_LOG_BLOCK_CHUNK,
) -> int:
    """
    掃描 Transfer 事件，以餘額推算目前持有人數。
    from_block 建議用該合約首次 mint 的區塊以減少 RPC。
    """
    balances: DefaultDict[str, int] = defaultdict(int)
    zero = ZERO_ADDRESS.lower()

    for log in _fetch_transfer_logs(
        w3,
        nft_contract,
        from_block=from_block,
        to_block=to_block,
        chunk_size=chunk_size,
    ):
        topics = log["topics"]
        if len(topics) < 3:
            continue
        from_addr = _topic_address(topics[1]).lower()
        to_addr = _topic_address(topics[2]).lower()

        if from_addr != zero:
            balances[from_addr] -= 1
            if balances[from_addr] <= 0:
                del balances[from_addr]
        if to_addr != zero:
            balances[to_addr] += 1

    return len(balances)


def fetch_holder_count(
    w3: Web3,
    nft_contract: str,
    *,
    from_block: int,
    to_block: Optional[int] = None,
    chunk_size: int = DEFAULT_LOG_BLOCK_CHUNK,
) -> Optional[int]:
    """優先嘗試鏈上 view；否則以 Transfer 事件計算。"""
    direct = _try_view_holder_count(w3, nft_contract)
    if direct is not None:
        return direct

    head = int(to_block if to_block is not None else w3.eth.block_number)
    start = max(0, int(from_block))
    if start > head:
        return 0
    try:
        return count_holders_from_transfers(
            w3,
            nft_contract,
            from_block=start,
            to_block=head,
            chunk_size=chunk_size,
        )
    except Exception:  # noqa: BLE001
        return None
