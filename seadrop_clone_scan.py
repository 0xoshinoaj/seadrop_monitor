"""掃描 OpenSea clone factory 並發送 upcoming Discord。"""

from __future__ import annotations

from typing import Optional

from web3 import Web3

from seadrop_clone_store import CloneStore
from seadrop_discord import DiscordNotifier
from seadrop_factory import is_create_clone_tx, parse_create_clone_tx
from seadrop_store import NftStore
from seadrop_upcoming_profile import UpcomingCloneProfile, build_upcoming_clone_profile
from utils.console import print_error, print_success, print_warn
from utils.rpc_profiles import format_explorer_tx, get_chain_profile

SEADROP_CLONE_FACTORY = "0x008EbCCaE39d001200c3003c3225ce0A00690066"


def _tx_input_bytes(raw) -> bytes:
    if isinstance(raw, str):
        return bytes.fromhex(raw.strip().removeprefix("0x"))
    return raw


def scan_factory_new_clones(
    w3: Web3,
    *,
    store: CloneStore,
    chain_key: str,
    from_block: int,
    to_block: int,
    clone_notifier: Optional[DiscordNotifier],
    native_symbol: str = "ETH",
    mint_store: Optional[NftStore] = None,
) -> int:
    factory = SEADROP_CLONE_FACTORY.lower()
    sent = 0
    for block_number in range(from_block, to_block + 1):
        try:
            block = w3.eth.get_block(block_number, full_transactions=True)
        except Exception as e:  # noqa: BLE001
            print_error(f"[clone] block {block_number}: {e}")
            continue
        for tx in block["transactions"]:
            to_addr = tx.get("to")
            if not to_addr or str(to_addr).lower() != factory:
                continue
            inp = _tx_input_bytes(tx["input"])
            if not is_create_clone_tx(inp):
                continue
            tx_hash = tx["hash"].hex()
            if not tx_hash.startswith("0x"):
                tx_hash = "0x" + tx_hash
            try:
                receipt = w3.eth.get_transaction_receipt(tx_hash)
            except Exception as e:  # noqa: BLE001
                print_error(f"[clone] receipt {tx_hash}: {e}")
                continue
            call = parse_create_clone_tx(
                tx_input=inp,
                tx_hash=tx_hash,
                block_number=block_number,
                receipt=receipt,
            )
            if not call.nft_contract:
                continue
            if store.is_seen(call.nft_contract):
                continue
            if not store.mark_seen(
                nft_contract=call.nft_contract,
                name=call.name,
                symbol=call.symbol,
                salt=call.salt,
                tx_hash=call.tx_hash,
                block_number=call.block_number,
            ):
                continue
            if mint_store and mint_store.is_blacklisted(chain_key, call.nft_contract):
                print_warn(
                    f"[clone] 略過黑名單 {call.name} `{call.nft_contract}`"
                )
                continue
            profile = build_upcoming_clone_profile(
                call, chain_key=chain_key, w3=w3
            )
            _print_clone_terminal(profile)
            if clone_notifier:
                chain_profile = get_chain_profile(chain_key)
                txn_url = format_explorer_tx(chain_profile, call.tx_hash)
                mint_wei = 0
                if profile.public_drop:
                    mint_wei = profile.public_drop.mint_price_wei
                try:
                    clone_notifier.send_upcoming_clone(
                        chain_key=chain_key,
                        native_symbol=native_symbol,
                        name=profile.name,
                        symbol=profile.symbol,
                        nft_contract=profile.nft_contract,
                        public_status=profile.public_status,
                        public_mint_text=profile.public_mint_text,
                        public_time_text=profile.public_time_text,
                        max_wallet_text=profile.max_wallet_text,
                        supply_text=profile.supply_text,
                        phases_text=profile.phases_text,
                        floor_text=profile.floor_text,
                        offer_text=profile.offer_text,
                        mint_price_wei=mint_wei,
                        block_number=profile.block_number,
                        txn_url=txn_url,
                        opensea_url=profile.opensea_url,
                        twitter_url=profile.twitter_url,
                        website_url=profile.website_url,
                        thumbnail_url=profile.thumbnail_url,
                    )
                except Exception as e:  # noqa: BLE001
                    print_error(f"[clone] Discord 失敗: {e}")
            sent += 1
    return sent


def _print_clone_terminal(profile: UpcomingCloneProfile) -> None:
    print_success(
        f"📋 [clone] {profile.name} ({profile.symbol}) "
        f"block {profile.block_number} · {profile.public_status}"
    )
    print(f"   `{profile.nft_contract}` | 公售 {profile.public_mint_text}")
    if profile.opensea_url:
        print(f"   {profile.opensea_url}")


def scan_factory_once(
    w3: Web3,
    *,
    store: CloneStore,
    chain_key: str,
    lookback_blocks: int,
    clone_notifier: Optional[DiscordNotifier],
    native_symbol: str = "ETH",
    mint_store: Optional[NftStore] = None,
) -> int:
    head = int(w3.eth.block_number)
    cursor = store.get_cursor()
    if cursor is None:
        from_block = max(0, head - lookback_blocks)
    else:
        from_block = cursor + 1
    if from_block > head:
        return 0
    sent = scan_factory_new_clones(
        w3,
        store=store,
        chain_key=chain_key,
        from_block=from_block,
        to_block=head,
        clone_notifier=clone_notifier,
        native_symbol=native_symbol,
        mint_store=mint_store,
    )
    store.set_cursor(head)
    return sent
