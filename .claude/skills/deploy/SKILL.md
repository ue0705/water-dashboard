---
name: deploy
description: 部署 water-meter 到 QNAP NAS 的流程、慣例、禁忌。任何時候要 build/push image、重啟容器、改 `.env`、或者使用者說「推上去」「重新部署」「deploy 看看」都讀這份。
---

# 部署 water-meter(arc42)

章節順序依 [arc42](https://arc42.org/),只寫部署相關內容;整體架構見專案根目錄的 `CLAUDE.md`。

## 1. 簡介與目標

把 Mac 上的程式碼送到 NAS、重建容器,並確認線上版本就是剛才那一版。

## 2. 架構限制

- 一律在 Mac 上跑 `./deploy.sh`,**絕不在 NAS 手動編輯程式碼**(會被下次部署覆蓋,版本號也會錯亂)。
- 動 `.env`、重啟容器、重 build image 前,**先問使用者**。
- QNAP 可能關閉 scp/sftp,所以用 `tar | ssh` 傳檔。

## 3. 情境與範疇

Mac 經 SSH 連到 NAS。連線設定放 `deploy.env`(不進 git),從 `deploy.env.example` 複製:

| 變數 | 意思 |
|---|---|
| `NAS_SSH` | `~/.ssh/config` 裡的主機別名 |
| `NAS_DIR` | NAS 上的專案資料夾 |
| `NAS_DOCKER` | QNAP docker 的絕對路徑(各台 volume 名稱不同) |
| `DASHBOARD_URL` | 儀表板內網網址,用於驗證 |

## 4. 解決方案策略

單向部署:Mac 是程式碼的權威版本,NAS 是設定與資料的權威版本。

## 5. 建構單元視角

| 檔案 | 角色 | 部署時 |
|---|---|---|
| `src/`、`Dockerfile`、`compose.yaml`、`pyproject.toml`、`uv.lock` | 程式碼 | 覆寫 |
| `config.toml` | 參數 | NAS 沒有才複製 |
| `.env` | 水號、token | NAS 沒有才建空檔(權限 600) |
| `data/` | SQLite | 不動 |

## 6. 執行時視角

1. 改 `pyproject.toml` 和 `src/water_meter/__init__.py` 的版本號(兩邊要一致),再跑 `uv lock`。
2. `uv run pytest`
3. `./deploy.sh`,它會依序:
   1. tar 程式碼到 NAS
   2. `docker compose build --build-arg BUILD_TIME=<UTC now>`
   3. `docker compose up -d`
   4. `docker image prune -f --filter dangling=true` 清掉舊的 `<none>` 映像
4. 驗證:

```bash
source deploy.env && curl -s "${DASHBOARD_URL%/}/api/version"
```

`version` 對上 `pyproject.toml`、`build_time` 對上 `deploy.sh` 印出的時間,才算成功。

## 7. 部署視角

NAS 上一個容器 `water-web`,埠 8790,掛載 `config.toml`(唯讀)與 `data/`。

## 8. 跨切關注

- **機密**:`.env` 內容絕不印到回覆、commit、PR 或 log。確認變數是否存在只用 `grep -c '^VAR_NAME=' .env`。
- **公開 repo**:真實水號、內網 IP、主機別名、帳單數字都不寫進任何會進 git 的檔案。

## 9. 架構決策

見 `CLAUDE.md` 的 ADR-006(Mac → NAS 單向部署)。

## 10. 品質需求

線上版本與 build time 可核對;部署後 `data/`、`.env`、`config.toml` 不變。

## 11. 風險與常見狀況

| 狀況 | 處理 |
|---|---|
| 容器 DNS 解析失敗 | `compose.yaml` 已設 `dns: [8.8.8.8, 1.1.1.1]` |
| 要砍掉容器重來 | `docker compose down` 再 `up -d --build`,**先問使用者** |
| 要看 log | Container Station,或在 NAS 上 `docker logs -f water-web` |

## 12. 術語

- **dangling image**:重建後失去名稱的舊映像,顯示為 `<none>`。
- **build time**:`deploy.sh` 注入的 UTC 時間,網頁上顯示為台北時間。
