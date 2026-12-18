# 用水量儀表板(water-meter)

多戶自動抓取的水費/度數儀表板,是家庭數位孿生裡和瓦斯、電並列的「水」:
每天中午從水公司網站抓新帳單 → 本機 SQLite → 換算每日用量與水費。

架構沿用 [gas_camera](https://github.com/ue0705/gas_camera) 與
[taipower-ami-power-meter-dashboard](https://github.com/ue0705/taipower-ami-power-meter-dashboard):
Python + Flask + SQLite,Docker 部署在 QNAP NAS,儀表板埠 **8790**(瓦斯 8788、電 8789)。

## 支援的水公司

| provider | 水公司 | 查詢方式 |
|---|---|---|
| `tpwaterworks` | 台北自來水事業處(北水處)| 水號 + 驗證碼(ddddocr 自動解)|
| `taiwanwater` | 台灣自來水公司(台水)| **抓取器尚未完成**,等網站維護結束後實作 |

**台水目前狀態**:2026-12 台水 e 櫃台整段(包含 `/ch/EQuery/*` 和 `/ch/OnlinePayment`)處於系統維護中,無法觀察查詢流程。抓取器已有骨架,偵測到維護頁會回報狀態;網站恢復後需跑一次 `inspect`,收集頁面樣本才能補上解析規則。目前台水那戶可以用 `import-bills` 從官網複製水費清單匯入歷史帳單。

## 儀表板功能

- **每戶分頁**:上方切換,每戶各自獨立(資料、水費設定都獨立)
- **摘要卡片**:目前度數、近 7 天、本月、本期用量與水費、本期預估水費
- **每日用水圖**:30 天～1 年,兩次抄表間用量平均分攤,以淺色標示「估算」
- **水表度數走勢圖**(時間軸,跨 4 年都能看)
- **帳單**:自動抓/匯入的帳單,列出「帳單 vs 試算」差額,校正費率用
- **讀數紀錄**:可編輯度數/時間/狀態、刪除
- **抓取紀錄**:每次排程結果,成功失敗一覽
- **水費設定(每戶)**:基本費、分段累進、水源保育費、污水下水道費
- **立即抓取**按鈕:強制跑一次
- 夜間/日間主題

### 抓取排程

- 每天 **中午 12:00** 自動跑一次(可在 `config.toml` 的 `[schedule]` 改)
- 失敗後在 30、90、240 分鐘後各再試一次
- 發現新帳單或連續失敗會發 Discord 通知(設 `DISCORD_WEBHOOK_URL`)
- 帳單以 `(meter_id, period_start, period_end)` 去重,重複抓無害

### 合理性檢查

- 讀數比前一筆小 → **可疑**(水表不會倒退)
- 平均每天用量超過 `max_per_day`(預設 5 度)→ **待確認**
- 只有「正常」讀數計入用量與水費

## Mac 開發

```bash
uv sync
cp .env.example .env               # 改 WATER_METERS 成你自己的水號
uv run water-meter meters          # 確認設定讀到
uv run water-meter run --dev       # http://127.0.0.1:8790/
uv run water-meter fetch           # 立刻抓所有水表
uv run water-meter fetch linkou    # 只抓一戶
uv run water-meter add linkou 500  # 手動加讀數(現在時間)
```

資料庫在 `data/water.db`(可用 `WATER_DATA_DIR` 改位置)。

### 從官網清單匯入歷史帳單

兩個水公司網站都有「水費查詢」頁,把結果列表選取複製貼成文字檔,就能一次灌入:

```bash
# 從北水處水費列表(每行「115年12月 250 元 10 度 已繳清」)
uv run water-meter import-bills yangmingshan ~/yangming.txt \
    --anchor-end-date 2026-12-01 --anchor-end-reading 300
# --anchor 兩個值從任一期明細抓:「本期指針」對應 end_reading,該期 period_end 當 anchor-end-date
# 有錨點時會從明細往前推算每一期的指針,度數走勢圖就不會是空的

# 從台水水費列表(每行含「2026/09/01-2026/10/31」計費期間)
uv run water-meter import-bills linkou ~/linkou.txt \
    --anchor-end-date 2026-10-31 --anchor-end-reading 500
```

## 正式環境(QNAP NAS + Docker)

```bash
cp deploy.env.example deploy.env    # 填 NAS 的 SSH 別名、路徑
./deploy.sh
```

`deploy.sh` 會傳程式碼並 `docker compose up -d --build`;NAS 上已有的 `config.toml`、`data/`、`.env` 不會被覆寫。

## 之後接感測器(階段 D)

在 NAS 的 `.env` 設 `INGEST_TOKEN`,重啟容器。感測器定時推送**累積度數**:

```bash
curl -X POST http://<NAS_IP>:8790/api/ingest \
  -H "Authorization: Bearer $INGEST_TOKEN" -H "Content-Type: application/json" \
  -d '{"meter_id": "linkou", "value": 500.5}'
```

## API(皆帶 `?meter=<id>`,ingest 在 body)

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/api/meters` | 列出所有水表 |
| GET | `/api/summary` | 摘要 |
| GET | `/api/daily?days=90` | 每日用量 |
| GET | `/api/trend?days=365` | 讀數走勢 |
| GET/POST | `/api/readings` | 讀數列表/新增 |
| PATCH/DELETE | `/api/readings/<id>` | 編輯/刪除 |
| POST | `/api/ingest` | 感測器推送(Bearer token) |
| GET/POST/DELETE | `/api/bills` `/api/bills/<id>` | 帳單 |
| GET/PUT | `/api/settings` | 水費參數 |
| GET | `/api/fetches` | 抓取紀錄 |
| POST | `/api/fetch` | 立刻抓取 |

## 檔案

```
config.toml                    參數(中文註解)
src/water_meter/
  __main__.py                  CLI(run / fetch / add / import-bills / summary / meters)
  config.py                    讀 config.toml 與環境變數
  meters.py                    從 WATER_METERS 讀水表登記
  storage.py                   SQLite(meters / readings / bills / fetches / settings)
  check.py                     合理性檢查
  usage.py                     累積讀數 → 每日用量、區間用量
  billing.py                   分段累進水費
  backfill.py                  複製貼上的水費列表解析器
  notify.py                    Discord webhook
  scheduler.py                 每日中午排程
  service.py                   業務邏輯(多戶、抓取協調)
  dashboard.py                 Flask API
  fetchers/
    base.py                    BaseFetcher / FetchedBill / FetchError
    tpwaterworks.py            北水處(水號 + CAPTCHA)
    taiwanwater.py             台水(等網站恢復)
  templates/dashboard.html
tests/
```
