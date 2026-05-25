"""載入 config.toml（監測與熱門門檻）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.toml"


@dataclass(frozen=True)
class HotConfig:
    window_seconds: int = 300
    min_txs: int = 10
    min_qty: int = 0
    cooldown_seconds: int = 300


@dataclass(frozen=True)
class CloneFactoryConfig:
    enabled: bool = True
    chain_key: str = "eth_mainnet"
    lookback_blocks: int = 2000
    db_path: str = "data/create_clone.db"


@dataclass(frozen=True)
class AppConfig:
    poll_interval_seconds: float = 15.0
    confirmations: int = 2
    lookback_blocks: int = 500
    chains: Tuple[str, ...] = ("eth_mainnet",)
    hot: HotConfig = HotConfig()
    clone_factory: CloneFactoryConfig = CloneFactoryConfig()


def load_app_config(path: str | Path | None = None) -> AppConfig:
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.is_file():
        return AppConfig()

    with cfg_path.open("rb") as f:
        raw = tomllib.load(f)

    monitor = raw.get("monitor", {})
    hot_raw = raw.get("hot", {})

    chains_raw = monitor.get("chains", ["eth_mainnet"])
    if isinstance(chains_raw, str):
        chains = (chains_raw.strip(),)
    else:
        chains = tuple(str(c).strip() for c in chains_raw if str(c).strip())

    hot = HotConfig(
        window_seconds=int(hot_raw.get("window_seconds", 300)),
        min_txs=int(hot_raw.get("min_txs", 10)),
        min_qty=int(hot_raw.get("min_qty", 0)),
        cooldown_seconds=int(hot_raw.get("cooldown_seconds", 300)),
    )

    clone_raw = raw.get("clone_factory", {})
    clone_factory = CloneFactoryConfig(
        enabled=bool(clone_raw.get("enabled", True)),
        chain_key=str(clone_raw.get("chain_key", "eth_mainnet")).strip()
        or "eth_mainnet",
        lookback_blocks=int(clone_raw.get("lookback_blocks", 2000)),
        db_path=str(clone_raw.get("db_path", "data/create_clone.db")),
    )

    return AppConfig(
        poll_interval_seconds=float(monitor.get("poll_interval_seconds", 15.0)),
        confirmations=int(monitor.get("confirmations", 2)),
        lookback_blocks=int(monitor.get("lookback_blocks", 500)),
        chains=chains or ("eth_mainnet",),
        hot=hot,
        clone_factory=clone_factory,
    )
