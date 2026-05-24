"""OpenSea SeaDrop 1.0 監測用常數。"""

from typing import Dict, FrozenSet

# 各鏈相同部署位址（OpenSea 官方）
SEADROP_ADDRESS = "0x00005EA00Ac477B1030CE78506496e8C2dE24bf5"

# mint 函數選擇器（4 bytes）
SELECTOR_MINT_PUBLIC = "161ac21f"
SELECTOR_MINT_SIGNED = "4b61cd6f"
SELECTOR_MINT_ALLOW_LIST = "4300a4e6"

MINT_METHOD_SELECTORS: FrozenSet[str] = frozenset(
    {SELECTOR_MINT_PUBLIC, SELECTOR_MINT_SIGNED, SELECTOR_MINT_ALLOW_LIST}
)

MINT_METHOD_NAMES: Dict[str, str] = {
    SELECTOR_MINT_PUBLIC: "mintPublic",
    SELECTOR_MINT_SIGNED: "mintSigned",
    SELECTOR_MINT_ALLOW_LIST: "mintAllowList",
}

# SeaDropMint(address,address,address,address,uint256,uint256,uint256,uint256)
SEADROP_MINT_TOPIC = (
    "0xe90cf9cc0a552cf52ea6ff74ece0f1c8ae8cc9ad630d3181f55ac43ca076b7d6"
)

# eth_getLogs 單次查詢區塊上限（多數公共 RPC 支援 2k～10k）
DEFAULT_LOG_BLOCK_CHUNK = 2000
