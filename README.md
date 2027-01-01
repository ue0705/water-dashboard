# 用水量儀表板(water-meter)

[English version ↓](#water-usage-dashboard-english)

每天中午自動到水公司網站抓帳單,換算每日用量與水費,多戶放在同一頁比較。
支援台北自來水事業處(北水處)與台灣自來水公司(台水),在家裡的 NAS 上用 Docker 執行。

這是「家庭數位孿生」的水,另外兩個是瓦斯 [gas_camera](https://github.com/ue0705/gas_camera) 和電 [taipower-ami-power-meter-dashboard](https://github.com/ue0705/taipower-ami-power-meter-dashboard)。

> 本文件依 [arc42](https://arc42.org/) 架構文件格式編排。想直接用,看[快速開始](#快速開始);更細的設計說明在 [CLAUDE.md](CLAUDE.md)。

## 畫面

> 以下是示範畫面:水號、帳單、度數與水庫歷史走勢都是假資料,只有水庫目前的水情是水利署公開資料。

![總覽:石門、翡翠兩座水庫的蓄水率,下方是兩戶的用量與水費](docs/images/overview.png)

**每期帳單與水庫蓄水量走勢**

![兩戶每期帳單用量長條圖,下方是兩座水庫 30 天蓄水量走勢](docs/images/charts.png)

<details>
<summary>夜色主題與手機版</summary>

![夜色主題](docs/images/night.png)

<img src="docs/images/mobile.png" alt="手機版" width="320">

</details>

**怎麼運作**

1. 每天 12:00 到水公司網站查帳單,自動辨識驗證碼,新帳單存進資料庫並發 Discord
2. 每小時 35 分抓一次水庫水情,累積成走勢圖;連續一天抓不到就發 Discord
3. 打開網頁就能看到兩戶用量、水費試算與水庫現況

## 快速開始

需要 Python 3.12 與 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
cp .env.example .env                                   # 把 WATER_METERS 改成你的水號
uv run --env-file .env water-meter meters              # 確認設定讀得到
uv run --env-file .env water-meter run --dev           # http://127.0.0.1:8790/
```

`WATER_METERS` 每戶一段 `id:名稱:provider:水號`,用逗號分隔。`provider` 填 `tpwaterworks`(北水處)或 `taiwanwater`(台水)。

`.env` 已列在 `.gitignore`,**真實水號不要寫進其他檔案**。

## 1. 簡介與目標

- 不用自己上網查,帳單每天自動更新
- 多戶同一頁比較用量與水費
- 資料留在本機的 SQLite,不依賴雲端服務
- 預留感測器介面,之後可接流量計看即時用量

頁首畫出石門、翡翠兩座水庫,水面高度就是目前蓄水率,並顯示蓄水量、水位、單日進出水與集水區雨量(經濟部水利署開放資料,免金鑰)。太陽(夜色是月亮)笑臉代表帳單與水庫都同步正常,哭臉代表有資料沒同步到;滑鼠移上去(手機點一下)會列出每一項的最後同步時間與錯誤原因。配色可選日色、夜色或自動(06:00–18:00 日色)。站方每小時更新一筆、只留最近 24 小時,所以程式每小時抓一次並存進資料庫,累積成蓄水量走勢圖。

儀表板提供:目前度數、近 7 天與本月用量、本期水費試算與預估、每期帳單比較、每日用水圖、度數走勢、讀數與帳單管理、抓取紀錄、每戶獨立的費率設定、日夜主題。

## 2. 架構限制

- Python 3.12,只用 CPU
- 部署目標是 QNAP NAS 的 Container Station;有 Docker 的機器原則上都能跑
- 只在家用區域網路使用,**不要直接對外公開**(見[風險](#11-風險與技術負債))

## 3. 情境與範疇

```
北水處網站 ─┐                       ┌─ 瀏覽器(儀表板)
            ├─ HTTPS ─▶ water-meter ┤
台水網站   ─┘           :8790       ├─ Discord 通知(選用)
流量感測器 ── /api/ingest ─▲        └─ SQLite
```

水號只會送到對應水公司的查詢頁。

## 4. 解決方案策略

| 面向 | 做法 |
|---|---|
| 抓取 | 每家水公司一個 Fetcher;驗證碼用 ddddocr 在本機辨識,最多試 10 次 |
| 去重 | 同一戶、同一計費期間只存一筆,重複抓無害 |
| 用量 | 兩次讀數之間平均分攤到每天,以淺色標示「估算」 |
| 水費 | 基本費 + 分段累進 + 水源保育費 + 污水下水道費,費率每戶可調 |
| 合理性 | 度數倒退標「可疑」、日均超過上限標「待確認」,兩者都不計入用量 |

## 5. 建構單元視角

```
src/water_meter/
  __main__.py      命令列工具
  config.py        讀 config.toml 與環境變數
  meters.py        從 WATER_METERS 讀水表登記
  storage.py       SQLite
  check.py         讀數合理性檢查
  usage.py         累積讀數 → 每日用量
  billing.py       分段累進水費
  reservoir.py     水庫蓄水量(水利署開放資料)
  backfill.py      解析官網複製下來的帳單清單
  scheduler.py     每日排程
  notify.py        Discord 通知
  service.py       業務邏輯
  dashboard.py     Flask API
  fetchers/        北水處、台水的抓取程式
  templates/       儀表板網頁
tests/             自動測試
```

## 6. 執行時視角

每天 12:00(可在 `config.toml` 改)抓所有水表,之後 30、90、240 分鐘各再跑一次,避開網站短暫維護。有新帳單或第一次失敗時發 Discord 通知。

水庫資料每小時 35 分抓一次,失敗就下個小時再抓,24 小時內的缺口會自動補上。連續 24 次拿不到新資料時發一次 Discord,註明是連不上、HTTP 錯誤、格式不符還是網站停止更新;恢復時再通知一次。

### 命令列

以下省略 `uv run --env-file .env`:

```bash
water-meter fetch              # 立刻抓所有水表
water-meter fetch home_a       # 只抓一戶
water-meter add home_a 500     # 手動加一筆度數
water-meter summary            # 印出摘要
```

匯入歷史帳單:在水公司的查詢結果頁選取清單、貼成文字檔,再執行:

```bash
water-meter import-bills home_a bills.txt \
    --anchor-end-date 2026-10-31 --anchor-end-reading 500
```

兩個 `anchor` 選填,取自任一期帳單明細的截止日與「本期指針」,用來往前推算各期度數。

### API

除了 `/api/version`、`/api/sync`、`/api/meters`、`/api/reservoirs*` 和 `/api/ingest`,都用 `?meter=<id>` 指定水表。

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/api/version` | 版本與 build 時間 |
| GET | `/api/meters` | 所有水表(水號已遮罩) |
| GET | `/api/reservoirs` | 石門、翡翠水庫目前蓄水量 |
| GET | `/api/reservoirs/history?days=30` | 蓄水量走勢,`days=0` 為全部;超過 31 天每日一點 |
| GET | `/api/sync` | 每一項的同步狀態、最後同步時間與錯誤原因 |
| GET | `/api/summary` | 摘要 |
| GET | `/api/daily?days=90` | 每日用量 |
| GET | `/api/trend?days=365` | 度數走勢 |
| GET / POST | `/api/readings` | 讀數列表 / 新增 |
| PATCH / DELETE | `/api/readings/<id>` | 修改 / 刪除讀數 |
| GET / POST | `/api/bills` | 帳單列表 / 新增 |
| DELETE | `/api/bills/<id>` | 刪除帳單 |
| GET / PUT | `/api/settings` | 費率設定 |
| GET | `/api/fetches` | 抓取紀錄 |
| POST | `/api/fetch` | 立刻抓取 |
| POST | `/api/ingest` | 感測器推送累積度數(需 token) |

感測器推送範例,要先在 `.env` 設定 `INGEST_TOKEN`:

```bash
curl -X POST http://192.168.1.10:8790/api/ingest \
  -H "Authorization: Bearer $INGEST_TOKEN" -H "Content-Type: application/json" \
  -d '{"meter_id": "home_a", "value": 500.5}'
```

## 7. 部署視角

```bash
cp deploy.env.example deploy.env    # 填 NAS 的 SSH 別名與路徑
./deploy.sh
```

第一次部署後,要在 NAS 的 `.env` 填入 `WATER_METERS`,再重新啟動容器。NAS 上的 `config.toml`、`.env`、`data/` 之後都不會被覆寫。

## 8. 跨切關注

- **機密**:水號與 token 只放 `.env`,NAS 連線資訊只放 `deploy.env`,都不進 git。測試會擋下疑似真實的水號與內網 IP。
- **時間**:一律台北時間。
- **版本**:`pyproject.toml` 與 `src/water_meter/__init__.py` 要一致。

## 9. 架構決策

- **每家水公司寫一個 Fetcher**:兩家網站差異大,用設定檔描述反而更難懂。
- **本機辨識驗證碼**:不必把資料交給第三方,代價是 Docker 映像較大。
- **SQLite 單檔**:資料量小,不需要另外架資料庫。

完整紀錄見 [CLAUDE.md](CLAUDE.md#9-架構決策architectural-decisions)。

## 10. 品質需求

```bash
uv run pytest
```

- 帳單度數與金額直接取自水公司,不另外計算
- 單次抓取失敗不影響儀表板,也不影響其他水表

## 11. 風險與技術負債

- **儀表板沒有登入機制**:同網段的人都能讀取、修改、刪除資料,所以不要對外開 port。
- **網站改版會讓抓取失效**:失敗時會記錄並通知,需要改 Fetcher。
- **水費試算僅供參考**:預設是台水 13mm 水表的費率,請對照帳單調整。
- **前端寫死兩個水表 id**:`linkou`、`yangmingshan` 的顏色與排序在 `dashboard.html`,用其他 id 需自行修改。

請只查詢自己的水號,並遵守水公司網站的使用規範。

## 12. 術語

| 詞 | 意思 |
|---|---|
| 度 | 立方公尺,等於 1,000 公升 |
| 水號 | 水公司的用戶編號 |
| 讀數 / 指針 | 水表上的累積度數 |
| 本期 | 上次抄表到下次抄表,通常兩個月 |

## 授權

[MIT License](LICENSE)

---

# Water Usage Dashboard (English)

[中文版 ↑](#用水量儀表板water-meter)

Fetches water bills from the utility websites every day at noon, turns them into daily usage and cost estimates, and shows several households side by side on one page.
It supports Taiwan's two water utilities, the Taipei Water Department and the Taiwan Water Corporation, and runs in Docker on a home NAS.

This is the water part of a "home digital twin". The other two parts are gas, [gas_camera](https://github.com/ue0705/gas_camera), and electricity, [taipower-ami-power-meter-dashboard](https://github.com/ue0705/taipower-ami-power-meter-dashboard).

> This document follows the [arc42](https://arc42.org/) architecture template. To just use it, go to [Quick start](#quick-start). More design detail is in [CLAUDE.md](CLAUDE.md) (Chinese only).

## Screenshots

> These are demo screens. Account numbers, bills, readings and reservoir history are made up; only the current reservoir conditions are real, from Taiwan's Water Resources Agency open data. The dashboard interface is in Traditional Chinese only.

**Overview**: the Shimen and Feitsui reservoirs at the top, with usage and cost for two households below

![Overview: storage levels of the Shimen and Feitsui reservoirs, with usage and cost for two households below](docs/images/overview.png)

**Usage per bill, and reservoir storage over time**

![Bar chart of usage per billing period for two households, above a 30-day storage chart for two reservoirs](docs/images/charts.png)

<details>
<summary>Night theme and mobile layout</summary>

![Night theme](docs/images/night.png)

<img src="docs/images/mobile.png" alt="Mobile layout" width="320">

</details>

**How it works**

1. Every day at 12:00 it looks up bills on the utility websites, solves the CAPTCHA automatically, stores new bills in the database and sends a Discord message.
2. At 35 minutes past every hour it fetches reservoir data and builds up a storage chart. If there is no new data for a full day, it sends a Discord message.
3. Open the web page to see each household's usage, estimated cost and the current reservoir conditions.

## Quick start

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                                   # set WATER_METERS to your own account numbers
uv run --env-file .env water-meter meters              # check that the settings are read
uv run --env-file .env water-meter run --dev           # http://127.0.0.1:8790/
```

`WATER_METERS` has one `id:name:provider:account_number` entry per household, separated by commas. `provider` is `tpwaterworks` (Taipei Water Department) or `taiwanwater` (Taiwan Water Corporation).

`.env` is listed in `.gitignore`. **Do not put real account numbers in any other file.**

## 1. Introduction and goals

- Bills update daily, with no need to look them up yourself
- Compare usage and cost across households on one page
- Data stays in a local SQLite file, with no dependence on cloud services
- A sensor endpoint is ready, so a flow meter can be added later for live usage

The page header draws the Shimen and Feitsui reservoirs. The water surface shows the current storage percentage, alongside storage volume, water level, daily inflow and outflow, and rainfall in the catchment (Water Resources Agency open data, no API key needed). The sun (the moon at night) smiles when bills and reservoir data are syncing normally and cries when something failed to sync; hover over it (or tap on a phone) to see when each item last synced and any errors. The theme can be day, night or automatic (day from 06:00 to 18:00). The source publishes one record per hour and keeps only the last 24 hours, so the program fetches hourly and stores the records to build a storage chart.

The dashboard shows the current reading, usage for the last 7 days and this month, estimated cost for the current period, a comparison of bills, daily usage, and the reading trend. It also has reading and bill management, a fetch log, separate rates for each household, and day and night themes.

## 2. Constraints

- Python 3.12, CPU only
- The deployment target is Container Station on a QNAP NAS; other machines with Docker should work in principle
- For home network use only. **Do not expose it to the internet** (see [Risks](#11-risks-and-technical-debt))

## 3. Context and scope

```
Taipei Water Dept.  ─┐                       ┌─ Browser (dashboard)
                     ├─ HTTPS ─▶ water-meter ┤
Taiwan Water Corp.  ─┘           :8790       ├─ Discord alerts (optional)
Flow sensor ────────── /api/ingest ─▲        └─ SQLite
```

Account numbers are sent only to the matching utility's lookup page.

## 4. Solution strategy

| Topic | Approach |
|---|---|
| Fetching | One Fetcher per utility; CAPTCHAs are read locally with ddddocr, up to 10 attempts |
| Deduplication | One record per household and billing period, so repeated fetches are harmless |
| Usage | Usage between two readings is spread evenly over the days and shown in a lighter color as "estimated" |
| Cost | Base fee + tiered rates + water conservation fee + sewerage fee, adjustable per household |
| Sanity checks | A reading that goes backwards is marked "suspect"; a daily average above the limit is marked "pending". Neither counts toward usage |

## 5. Building blocks

```
src/water_meter/
  __main__.py      command-line tool
  config.py        reads config.toml and environment variables
  meters.py        reads the meter list from WATER_METERS
  storage.py       SQLite
  check.py         sanity checks for readings
  usage.py         cumulative readings → daily usage
  billing.py       tiered water rates
  reservoir.py     reservoir storage (Water Resources Agency open data)
  backfill.py      parses bill lists copied from the utility websites
  scheduler.py     scheduled jobs
  notify.py        Discord alerts
  service.py       business logic
  dashboard.py     Flask API
  fetchers/        fetchers for the two utilities
  templates/       dashboard page
tests/             automated tests
```

## 6. Runtime view

All meters are fetched daily at 12:00 (change it in `config.toml`), then again 30, 90 and 240 minutes later to get past short website maintenance. A Discord alert is sent for a new bill or a first failure.

Reservoir data is fetched at 35 minutes past every hour. A failed fetch is retried the next hour, and gaps of up to 24 hours fill in automatically. After 24 checks in a row with no new data, one Discord alert is sent saying whether the cause is a connection failure, an HTTP error, an unexpected format, or a source that has stopped updating. Another is sent on recovery.

### Command line

`uv run --env-file .env` is omitted below:

```bash
water-meter fetch              # fetch all meters now
water-meter fetch home_a       # fetch one household
water-meter add home_a 500     # add a reading by hand
water-meter summary            # print a summary
```

To import past bills, select the list on the utility's results page, paste it into a text file, then run:

```bash
water-meter import-bills home_a bills.txt \
    --anchor-end-date 2026-10-31 --anchor-end-reading 500
```

Both `anchor` options are optional. Take them from the end date and current reading (本期指針) on any one bill; they are used to work out the readings for earlier periods.

### API

All endpoints take `?meter=<id>` to select a meter, except `/api/version`, `/api/sync`, `/api/meters`, `/api/reservoirs*` and `/api/ingest`.

| Method | Path | Description |
|---|---|---|
| GET | `/api/version` | Version and build time |
| GET | `/api/meters` | All meters (account numbers masked) |
| GET | `/api/reservoirs` | Current storage of the Shimen and Feitsui reservoirs |
| GET | `/api/reservoirs/history?days=30` | Storage over time; `days=0` returns everything, and ranges over 31 days return one point per day |
| GET | `/api/sync` | Status, last sync time and any error for each item |
| GET | `/api/summary` | Summary |
| GET | `/api/daily?days=90` | Daily usage |
| GET | `/api/trend?days=365` | Reading trend |
| GET / POST | `/api/readings` | List / add readings |
| PATCH / DELETE | `/api/readings/<id>` | Edit / delete a reading |
| GET / POST | `/api/bills` | List / add bills |
| DELETE | `/api/bills/<id>` | Delete a bill |
| GET / PUT | `/api/settings` | Rate settings |
| GET | `/api/fetches` | Fetch log |
| POST | `/api/fetch` | Fetch now |
| POST | `/api/ingest` | Sensor pushes a cumulative reading (token required) |

Example sensor push. Set `INGEST_TOKEN` in `.env` first:

```bash
curl -X POST http://192.168.1.10:8790/api/ingest \
  -H "Authorization: Bearer $INGEST_TOKEN" -H "Content-Type: application/json" \
  -d '{"meter_id": "home_a", "value": 500.5}'
```

## 7. Deployment

```bash
cp deploy.env.example deploy.env    # set the NAS SSH alias and paths
./deploy.sh
```

After the first deployment, set `WATER_METERS` in `.env` on the NAS and restart the container. Later deployments never overwrite `config.toml`, `.env` or `data/` on the NAS.

## 8. Crosscutting concepts

- **Secrets**: account numbers and tokens live only in `.env`, and NAS connection details only in `deploy.env`. Neither is in git. A test blocks anything that looks like a real account number or internal IP address.
- **Time**: always Taipei time (UTC+8).
- **Version**: `pyproject.toml` and `src/water_meter/__init__.py` must match.

## 9. Architecture decisions

- **One Fetcher per utility**: the two websites differ so much that describing them in a config file would be harder to follow.
- **CAPTCHAs read locally**: no data goes to a third party, at the cost of a larger Docker image.
- **A single SQLite file**: there is little data, so no separate database server is needed.

The full record is in [CLAUDE.md](CLAUDE.md#9-架構決策architectural-decisions) (Chinese only).

## 10. Quality requirements

```bash
uv run pytest
```

- Billed usage and amounts come directly from the utility and are not recalculated
- A failed fetch affects neither the dashboard nor the other meters

## 11. Risks and technical debt

- **The dashboard has no login**: anyone on the same network can read, change and delete data, so do not open the port to the internet.
- **Website changes will break fetching**: failures are logged and reported, and the Fetcher then needs updating.
- **Cost estimates are for reference only**: the defaults are Taiwan Water Corporation rates for a 13 mm meter. Check them against your bill and adjust.
- **Two meter ids are hard-coded in the front end**: the colors and order of `linkou` and `yangmingshan` are set in `dashboard.html`. Edit that file if you use other ids.

Look up only your own account numbers, and follow the utility websites' terms of use.

## 12. Glossary

| Term | Meaning |
|---|---|
| Unit (度) | One cubic meter, or 1,000 liters |
| Account number (水號) | Customer number at the water utility |
| Reading (讀數 / 指針) | Cumulative volume shown on the meter |
| Current period (本期) | From the last meter reading to the next, usually two months |

## License

[MIT License](LICENSE)
