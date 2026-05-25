"""OpenSea ERC721SeaDropCloneFactory：createClone 解碼與新 clone 地址。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from eth_abi import decode as abi_decode
from web3 import Web3
from web3.types import LogReceipt, TxReceipt

# Ethereum mainnet OpenSea clone factory（Etherscan: ERC721SeaDropCloneFactory）
SEADROP_CLONE_FACTORY = "0x008EbCCaE39d001200c3003c3225ce0A00690066"
CREATE_CLONE_SELECTOR = bytes.fromhex("7e734c5a")


@dataclass(frozen=True)
class CreateCloneCall:
    name: str
    symbol: str
    salt: str
    tx_hash: str
    block_number: int
    nft_contract: Optional[str] = None


def is_create_clone_tx(tx_input: bytes | str) -> bool:
    if isinstance(tx_input, str):
        raw = tx_input.strip()
        data = bytes.fromhex(raw.removeprefix("0x"))
    else:
        data = tx_input
    return len(data) >= 4 and data[:4] == CREATE_CLONE_SELECTOR


def decode_create_clone_input(tx_input: bytes | str) -> Tuple[str, str, bytes]:
    """
    createClone(string name, string symbol, bytes32 salt)
    僅含名稱／符號／salt，不含價格或開賣時間。
    """
    if isinstance(tx_input, str):
        data = bytes.fromhex(tx_input.strip().removeprefix("0x"))
    else:
        data = tx_input
    if data[:4] != CREATE_CLONE_SELECTOR:
        raise ValueError("非 createClone 交易")
    name, symbol, salt = abi_decode(["string", "string", "bytes32"], data[4:])
    return str(name), str(symbol), salt


def clone_address_from_receipt(receipt: TxReceipt) -> Optional[str]:
    """
    從 createClone 交易 receipt 推斷新 NFT clone 地址。
    實測：clone 部署後事件皆由新合約地址發出。
    """
    factory = SEADROP_CLONE_FACTORY.lower()
    counts: dict[str, int] = {}
    for log in receipt["logs"]:
        addr = str(log["address"]).lower()
        if addr == factory:
            continue
        counts[addr] = counts.get(addr, 0) + 1
    if not counts:
        return None
    return max(counts, key=counts.get)


def parse_create_clone_tx(
    *,
    tx_input: bytes | str,
    tx_hash: str,
    block_number: int,
    receipt: Optional[TxReceipt] = None,
) -> CreateCloneCall:
    name, symbol, salt = decode_create_clone_input(tx_input)
    nft: Optional[str] = None
    if receipt is not None:
        nft = clone_address_from_receipt(receipt)
    return CreateCloneCall(
        name=name,
        symbol=symbol,
        salt="0x" + salt.hex(),
        tx_hash=tx_hash,
        block_number=block_number,
        nft_contract=nft,
    )
