# Changelog

本專案變更紀錄採 [Keep a Changelog](https://keepachangelog.com/zh-TW/1.1.0/) 格式。

## [Unreleased]

### Added

- SeaDrop mint 監測（`mintPublic` / `mintSigned` / `mintAllowList`）
- Discord 通知：新 NFT（🆕）、熱門 mint（🔥）
- OpenSea v2：Floor、Collection Top Offer（`offer_aggregates`）、Twitter / 官網連結
- Embed 欄位：Method、Supply、Holders、Price、Floor、Offer；Offer 標題與 mint 價比較（✅ / ❌）
- 欄位數值 inline code 樣式；底部 TXN / OpenSea / Twitter / 網站連結
- SQLite：`nft_collections`、`mint_events`、掃描 cursor、熱門冷卻
- 多鏈 RPC 設定（`utils/rpc.toml`）；預設僅 `eth_mainnet`
- `ban.py`：合約黑名單（互動或參數輸入），monitor 每輪重讀、完全略過封鎖合約

### Changed

- 預設監測鏈改為僅 Ethereum，縮短每輪掃描時間
- 熱門通知改為發送前原子佔位冷卻，降低重複推送
- 熱門門檻與輪詢設定移至 `config.toml`（CLI 仍可覆寫）

### Security

- `.env`、`data/seadrop_mints.db` 列入 `.gitignore`，勿提交 API 金鑰與本地資料庫
