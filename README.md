# SeaDrop Monitor

監測 OpenSea [SeaDrop](https://opensea.io/) 合約上的 NFT mint 活動，透過 Discord Webhook 推送 **新 NFT 首次 mint** 與 **熱門鑄造** 通知。

預設只監測 **Ethereum 主網**（`eth_mainnet`），可透過參數擴充其他鏈。

## 功能

- 監測 SeaDrop 的 `mintPublic`、`mintSigned`、`mintAllowList`
- **🆕 新 NFT**：某 NFT 合約第一次出現 mint 時通知一次
- **🔥 熱門**：同一合約在時間窗內 mint 筆數達門檻時通知（含冷卻）
- Discord Embed：Supply / Holders / Price / Floor / Offer、Offer 與 mint 價比較（標題 ✅❌）、底部連結（TXN / OpenSea / Twitter / 網站）
- OpenSea API v2：Floor、Collection Top Offer、社群連結
- SQLite 紀錄 mint 與掃描進度
- **`ban.py`**：封鎖指定合約，監測程式完全略過（可與背景 monitor 並用）

## 需求

- Python 3.9+
- 可用的 EVM RPC（見 `utils/rpc.toml`）
- [OpenSea API Key](https://docs.opensea.io/reference/api-overview)（Floor / Offer）
- Discord Webhook URL

## 安裝

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# 編輯 .env 填入 OPENSEA_API_KEY、DISCORD_WEBHOOK_URL
```

## 設定

在 `.env` 中設定（範例見 `.env.example`）：

| 變數 | 說明 |
|------|------|
| `OPENSEA_API_KEY` | OpenSea API v2 金鑰 |
| `DISCORD_WEBHOOK_URL` | 預設 Discord Webhook |
| `DISCORD_WEBHOOK_ETH` | ETH 專用 Webhook（優先於預設） |

RPC 端點請編輯 `utils/rpc.toml`。

### `config.toml`（熱門門檻等）

專案根目錄的 `config.toml` 控制監測與 **🔥 熱門** 條件：

```toml
[hot]
window_seconds = 300   # 統計視窗（秒），300 = 近 5 分鐘
min_txs = 10           # 視窗內至少幾筆 mint 交易
min_qty = 0            # 視窗內至少 mint 幾個 NFT（0 = 不檢查）
cooldown_seconds = 300 # 同合約兩次熱門通知間隔
```

CLI 可臨時覆寫，例如 `--hot-min-txs 15`。

## 使用

### 啟動監測

```bash
python3 monitor_seadrop.py
```

常用參數：

```bash
python3 monitor_seadrop.py --poll-interval 10    # 每輪間隔（秒，預設 15）
python3 monitor_seadrop.py --once               # 只掃一輪
python3 monitor_seadrop.py --no-discord         # 僅終端輸出
python3 monitor_seadrop.py --hot-min-txs 15       # 覆寫 config.toml 熱門門檻
python3 monitor_seadrop.py --chains eth_mainnet   # 預設僅 ETH
```

首次執行會建立 `data/seadrop_mints.db`（已列入 `.gitignore`，不會上傳）。

### 封鎖合約（黑名單）

與 monitor 共用同一資料庫；monitor 在背景執行時也可單獨執行：

```bash
# 互動輸入合約
python3 ban.py

# 或直接帶地址
python3 ban.py 0x你的NFT合約地址
```

封鎖後：不記錄 mint、不發新 NFT / 熱門通知，並清除該合約既有 mint 統計。

## 專案結構

```
monitor_seadrop.py    # 主程式
ban.py                # 黑名單
seadrop_store.py      # SQLite
seadrop_discord.py    # Discord Embed
seadrop_opensea.py    # OpenSea API
seadrop_nft_info.py   # 鏈上 NFT 資訊
seadrop_holders.py    # Holder 統計
seadrop_constants.py  # SeaDrop 常數
seadrop_config.py     # 讀取 config.toml
config.toml           # 監測 / 熱門門檻
utils/                # RPC 與終端輸出
data/                 # 本地資料庫（gitignore）
```

## 授權

請依專案需求自行標註；若未指定則以倉庫設定為準。
