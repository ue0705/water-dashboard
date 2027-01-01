# water-meter 架構文件(arc42)

本文件遵循 [arc42](https://arc42.org/) 架構文件範本。Claude 讀這份就能理解整個專案,不必爬每個檔案。
使用說明見 [README.md](README.md),部署操作見 [deploy skill](.claude/skills/deploy/SKILL.md)。

---

## 1. 簡介與目標(Introduction and Goals)

**是什麼**:家用「用水量」儀表板。每天中午自動從兩家水公司網站抓帳單、換算每日用量、估算水費、呈現在同一頁上比較。

**為什麼**:家庭數位孿生的第三面(瓦斯 8788、電 8789、水 **8790**),與 [gas_camera](https://github.com/ue0705/gas_camera)、[taipower-ami-power-meter-dashboard](https://github.com/ue0705/taipower-ami-power-meter-dashboard) 同一套風格與部署模式。

**核心目標**
1. 兩戶(一戶北水處、一戶台水)共用一頁對照
2. 自動抓(C 階段);之後接 ESP32 流量計(D 階段)
3. 離線/低維護:本機 SQLite,無雲端依賴

**Stakeholders**:自己一人開發、維運、使用。

---

## 2. 架構限制(Architecture Constraints)

| 類別 | 限制 |
|---|---|
| 平台 | QNAP NAS + Container Station(Docker 20.x) |
| 執行時 | Python 3.12,僅 CPU,無 GPU |
| 網路 | NAS 在家庭 LAN,對外只走 HTTPS 爬水公司網站;不開 inbound |
| 依賴 | uv 管理相依;ddddocr 離線 OCR(帶 ONNX Runtime) |
| 資料 | SQLite 單檔,無外部 DB |
| 安全 | repo 是 **public**。真實水號、token 只放 `.env`,NAS 連線資訊只放 `deploy.env`,兩者都不進 git;範例、測試、文件、commit、PR 一律用假值 |
| 語言 | 所有 commit/UI/文件/討論一律繁體中文 |
| 部署 | Mac 上跑 `./deploy.sh`,絕不手動在 NAS 編輯程式碼 |

---

## 3. 情境與範疇(Context & Scope)

```
         ┌──────────────────────────┐
         │   台北自來水事業處        │
         │ mbr.water.gov.taipei      │
         └──────────┬───────────────┘
                    │ HTTPS + CAPTCHA
                    ▼
┌──────────────────────────────────────┐        ┌─────────────┐
│  water-meter (QNAP NAS:8790)        │◀──────▶│  使用者瀏覽器 │
│                                      │ HTTP   └─────────────┘
│  Flask + APScheduler + SQLite        │
└──────────┬───────────────────────────┘
           │ HTTPS + CAPTCHA
           ▼
┌──────────────────────────┐          ┌──────────────┐
│    台灣自來水公司         │          │  Discord     │
│  www.water.gov.tw         │          │  Webhook     │
└──────────────────────────┘          └──────▲───────┘
                                              │
                                      新帳單 / 抓取失敗
```

**外部介面**
- **出**:兩家水公司水費查詢端點(需要 CSRF token + CAPTCHA)、經濟部水利署開放資料(水庫水情,免金鑰)、Discord webhook(選用)
- **入**:使用者瀏覽器(dashboard UI)、未來 ESP32 流量計 `/api/ingest`

---

## 4. 解決方案策略(Solution Strategy)

| 面向 | 策略 |
|---|---|
| 抓取 | 每家水公司一個 `Fetcher`,繼承 `BaseFetcher`,實作 `fetch() -> FetchResult`。CAPTCHA 用 `ddddocr` 離線 OCR,失敗自動重試最多 10 次。 |
| 排程 | APScheduler,每日 12:00 跑所有 meter;+30/+90/+240 分鐘固定再各跑一次(不論前次成敗,靠去重保證無害)。 |
| 去重 | 帳單以 `(meter_id, period_start, period_end)` 去重,重複抓取無害。 |
| 用量換算 | 讀數是累積量;區間用量 = 線性內插後相減;日分攤用於跨多日的抄表間隔。 |
| 水費試算 | 每戶獨立的 `Tariff`(基本費 + 分段累進 + 水源保育費 + 污水下水道費),雙月抄表時各段上限自動 x2。 |
| 合理性檢查 | 讀數倒退 → suspect;超過 `max_per_day` → pending;只有 ok 的讀數進入統計。 |
| 水庫水情 | 每小時 35 分抓一次(啟動時也抓),逐時值累積在 `reservoir_levels`,站方只留 24 小時所以無法回補更早的。開頁時若快取過期也會抓:成功快取 30 分鐘、失敗 5 分鐘後再試;最後成功值存 `settings`,站方掛掉時顯示舊值並標示。連續 24 次沒有新觀測值發一次 Discord(計數存 `settings`,重啟不歸零),恢復時再發一次。 |
| 前端 | 單一 HTML + Chart.js,兩戶同頁,綠色插畫風,行動裝置響應式。 |

---

## 5. 建構單元視角(Building Block View)

### 5.1 L1 — 容器視角

```
┌──────────────────────────────────────────────┐
│         water-web (Docker container)         │
│  ┌────────────┐  ┌────────────┐  ┌────────┐ │
│  │  Flask     │  │ APScheduler│  │ SQLite │ │
│  │ dashboard  │─▶│  排程/重試  │  │        │ │
│  └────────────┘  └────────────┘  └────────┘ │
│         ▲                ▲            ▲      │
│         │                │            │      │
│         └──────┬─────────┴────────────┘      │
│                ▼                              │
│        ┌───────────────┐                     │
│        │ WaterService  │                     │
│        │ (business)    │                     │
│        └───────┬───────┘                     │
│                ▼                              │
│  ┌──────────────┐  ┌──────────────┐          │
│  │ tpwaterworks │  │ taiwanwater  │          │
│  │  Fetcher     │  │  Fetcher     │          │
│  └──────────────┘  └──────────────┘          │
└──────────────────────────────────────────────┘
```

### 5.2 L2 — 模組清單(`src/water_meter/`)

| 模組 | 責任 |
|---|---|
| `__main__.py` | CLI(run / fetch / add / import-bills / summary / meters) |
| `config.py` | 讀 `config.toml` 與環境變數成 `Config` dataclass |
| `meters.py` | 從 `WATER_METERS` 解析多戶水表登記 |
| `storage.py` | SQLite schema:meters / readings / bills / fetches / reservoir_levels / settings |
| `check.py` | 讀數合理性分類器 |
| `usage.py` | 累積讀數 → 每日用量 / 區間用量(含線性內插、估算標記) |
| `billing.py` | 分段累進水費計算、月份加法(月底 clamp) |
| `backfill.py` | 官網複製貼上的水費清單解析器 + 讀數鏈式回推 |
| `reservoir.py` | 石門/翡翠水庫:水利署開放資料解析 + 快取 + 走勢 |
| `notify.py` | Discord webhook(silent if no URL) |
| `scheduler.py` | APScheduler Asia/Taipei 時區 cron:中午抓帳單 + 補跑、每小時抓水庫 |
| `service.py` | `WaterService`:多戶資料協調、`fetch_now()` 編排 |
| `dashboard.py` | Flask app、API 路由、`/api/version` |
| `fetchers/base.py` | `BaseFetcher` / `FetchedBill` / `FetchResult` / `FetchError` |
| `fetchers/tpwaterworks.py` | 北水處(水號 + 4 碼英數 CAPTCHA) |
| `fetchers/taiwanwater.py` | 台水(水號 + 5 碼數字 CAPTCHA) |
| `templates/dashboard.html` | 單頁 UI(綠色插畫風,Chart.js 4) |

---

## 6. 執行時視角(Runtime View)

### 6.1 每日自動抓取流程

```
12:00 APScheduler trigger
      │
      ▼
WaterService.fetch_now(meter_id)  ─┐  for each meter
      │                            │
      ▼                            │
Fetcher.fetch():                   │
  1. GET 查詢頁 → CSRF token      │
  2. GET CAPTCHA 圖片 → ddddocr   │  失敗 → retry up to 10
  3. POST 水號 + token + 驗證碼   │
  4. 解析結果表格 → FetchResult   │
      │                            │
      ▼                            │
Storage: INSERT bills (dedup on UNIQUE)
Storage: INSERT reading (帳單有指針時才寫)
Storage: INSERT fetch log (ok/fail + message)
      │
      ▼
notify.discord_if_new_or_error()
```

+30 / +90 / +240 分鐘的補跑是固定的 cron job,每天都會執行,不看前次成敗。

### 6.2 使用者查看儀表板

```
Browser GET /         → dashboard.html (Chart.js)
Browser GET /api/meters → [{ id, name, provider, account_mask }]
Browser GET /api/reservoirs → { items: [{ id, percent, volume, … }], stale }
Browser GET /api/reservoirs/history?days=30 → 蓄水量走勢
Browser GET /api/sync → { ok, items: [{ name, ok, last, error }] }(頁首太陽/月亮的表情與提示框)
Browser GET /api/summary?meter=<id>
Browser GET /api/daily?meter=<id>&days=90
Browser POST /api/fetch?meter=<id>  → 立即觸發一次 fetch
```

---

## 7. 部署視角(Deployment View)

```
┌─────────────────────────┐          ┌─────────────────────────────┐
│       Mac (dev)         │  ssh     │       QNAP NAS              │
│                         │ tar │    │                             │
│  ./deploy.sh ──────────▶│─────┴───▶│  /share/Container/          │
│   • tar 程式碼           │          │    water-dashboard/         │
│   • 保留 .env/data       │          │  ├─ Dockerfile              │
│   • docker compose build │          │  ├─ compose.yaml            │
│   • docker image prune   │          │  ├─ config.toml (保留)       │
└─────────────────────────┘          │  ├─ .env        (保留)       │
                                      │  ├─ data/       (保留)       │
                                      │  └─ Container Station       │
                                      │     └─ water-web :8790      │
                                      └─────────────────────────────┘
```

**不變條件**
- `config.toml`、`.env`、`data/` 永遠在 NAS 上生效,不會被 `deploy.sh` 覆寫
- 絕不在 NAS 手動改程式碼(會被下次 deploy 覆蓋,版本號也錯亂)
- 版本號同步:`pyproject.toml` 與 `__init__.py` 必須一致,`/api/version` 可查

---

## 8. 跨切關注(Crosscutting Concepts)

| 概念 | 做法 |
|---|---|
| **錯誤處理** | `FetchError` 只在 Fetcher 層拋,上層轉成 fetch log + Discord。Flask 路由回 4xx/5xx JSON。 |
| **日誌** | Python `logging`,INFO 級別。Docker logs 可從 Container Station 看。 |
| **時間** | 全部 Asia/Taipei;ISO 8601 字串進出 API;SQLite 存 TEXT。 |
| **版本** | `__version__` 單一來源為 `pyproject.toml`,`__init__.py` 手動同步;`BUILD_TIME` 從 Dockerfile ARG 注入。 |
| **安全** | 所有秘密走 `.env`(永不進 repo);API `/api/ingest` 用 Bearer token,未設 `INGEST_TOKEN` 時回 403。`test_repo_has_no_real_identifiers` 會擋下疑似真實水號與內網 IP。 |
| **去重** | 帳單 `UNIQUE(meter_id, period_start, period_end)`,讀數以 `(meter_id, ts)` 近似去重。 |
| **i18n** | 全繁中。 |

---

## 9. 架構決策(Architectural Decisions)

**ADR-001:每水公司一個 Fetcher class**
不走統一的「表單欄位 config」路線。每家網站的 CSRF/CAPTCHA/分頁差異太大,config 會比 code 還難懂。代價:新增水公司要寫 code,但平台就兩家。

**ADR-002:ddddocr 離線 OCR**
不用雲端 CAPTCHA 服務(付費、網路延遲、把水號送出去)。代價:image 體積多 ~300MB(onnxruntime + opencv);靠多階段 build 和重試降低影響。

**ADR-003:SQLite 單檔**
一個家庭、兩個水表,寫入頻率極低。不開 Postgres container。代價:無多寫入者(無關)、無複雜查詢(無關)。

**ADR-004:Flask 而非 FastAPI**
全程同步(抓取、寫 DB、算水費都是同步),不需要 async 的理由。Flask + Waitress 夠用,與 gas_camera 一致。

**ADR-005:兩戶同頁而非一戶一頁**
PR 來自 taipower #3 的綠色插畫風。使用者的主要需求是「比較」,所以是 side-by-side 卡片 + grouped bar。

**ADR-006:Mac → NAS 單向 deploy**
不在 NAS 手動改,也不接 GitHub Actions 自動 deploy。原因:single-user,偶爾改,希望變更可見且可回滾。

**ADR-007:真實識別資料不進 git**
初期曾把真實水號寫進範例與測試,事後改寫歷史並重建 repo。現在水號只放 `.env`,範例用全 0 假值,並由測試把關。代價:換環境要自己填 `.env`。

**ADR-008:水庫資料直接用水利署開放資料**
不抓 water.taiwanstat.com(它也是轉用水利署資料,且更新較慢),也不碰有機器人防護的 fhy.wra.gov.tw。代價:兩座水庫與供水對象寫死在 `reservoir.py`,插畫寫死在 `dashboard.html`。

---

## 10. 品質需求(Quality Requirements)

| 面向 | 目標 |
|---|---|
| **可用性** | 99% dashboard up。單次 fetch 失敗 OK,重試機制補。 |
| **準確性** | 帳單度數與水公司一致(dedup + 直接解析,無計算);估算水費與帳單差 < 5%(靠使用者校正費率)。 |
| **效能** | Fetch 目標 < 10 秒/戶(含 CAPTCHA 重試);API p95 < 200ms;dashboard FCP < 1s(本機 LAN)。 |
| **維護性** | 單人半年回來看也能動;模組 < 200 行;繁中註解 + arc42。 |
| **可觀測性** | 每次 fetch 寫 log;`/api/version` 可核對剛 deploy 的 build time。 |

---

## 11. 風險與技術負債(Risks & Technical Debt)

| 風險 | 說明 | 減緩 |
|---|---|---|
| 水公司網站改版 | CSRF 欄位名、CAPTCHA 格式、表格 class 都可能變 | 解析失敗時走到 fallback;Discord 會告警 |
| CAPTCHA 加強 | 若換成 reCAPTCHA / slide puzzle,ddddocr 搞不定 | 要改走人工補填 + 增加前端表單;目前沒發生 |
| 台水 e 櫃台維護 | 這類政府網站偶有數週維護 | Fetcher 偵測維護頁回 FetchError,不會 crash 排程 |
| 儀表板 API 無登入 | 除 `/api/ingest` 外,同網段任何人都能讀取、修改、刪除資料 | 只在家用 LAN 使用,不要對外開 port 或掛反向代理 |
| Image 肥(534MB) | 主要來自 ddddocr → onnxruntime + opencv-python-headless | 多階段 build + 清 cache 已處理;再瘦要拆 OCR sidecar |
| 水表口徑不同 | 預設費率是 13mm;大口徑的基本費較高,估算水費會偏低 | 使用者在 UI「設定」調整,不動 code |

**技術負債**
- `inspect-taiwanwater` 這個 CLI 命令還沒做(本來要收集維護後的頁面樣本)
- 單期帳單明細(本期/上期指針的真實讀數)還沒抓;目前靠 `chain_readings` 推算
- 前端把 `linkou` / `yangmingshan` 兩個水表 id 的顏色與排序寫死,別人套用要改 `dashboard.html`
- 沒 CI;依賴 `uv run pytest` 手動跑

---

## 12. 術語(Glossary)

| 詞 | 意思 |
|---|---|
| 北水處 | 台北自來水事業處(`tpwaterworks`) |
| 台水 | 台灣自來水公司(`taiwanwater`) |
| 水號 | 水公司的用戶識別碼(台水 11 碼:站所 2 + 用戶 8 + 檢算 1) |
| 讀數 / reading | 水表上的累積量(度,m³) |
| 帳單 / bill | 某一期(通常兩個月)的度數與金額 |
| 度 | 立方公尺(m³)= 1,000 公升 |
| anchor | 從一期已知的本期指針,鏈式往前推算其他期的讀數 |
| CAPTCHA | 水公司頁面上的驗證圖(北水 4 碼英數、台水 5 碼數字) |
| Container Station | QNAP 自己的 Docker 管理界面 |
