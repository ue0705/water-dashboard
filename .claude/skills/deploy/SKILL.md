---
name: deploy
description: 部署 water-meter 到 QNAP NAS 的流程、慣例、禁忌。任何時候要 build/push image、重啟容器、改 `.env`、或者使用者說「推上去」「重新部署」「deploy 看看」都讀這份。
---

# 部署 water-meter

## 流程(一律在 Mac 上跑)

```bash
./deploy.sh
```

這個腳本會:
1. tar 程式碼 → NAS(排除 `.venv/`、`data/`、`.env`、`deploy.env`、`config.toml`、`.pytest_cache/`、`__pycache__/`)
2. 第一次沒有 `config.toml` 才複製;之後 NAS 上那份是真實生效版本
3. 第一次沒有 `.env` 才建空檔(600 權限),內容要**人工在 NAS 編輯**
4. `docker compose build --build-arg BUILD_TIME=<UTC now> && docker compose up -d`
5. `docker image prune -f --filter dangling=true` 清掉這次 build 留下的舊 `<none>` 映像(0.4.0 起)
6. 印出驗證指令:`curl -s $DASHBOARD_URL/api/version`

## 不變條件

- **絕不在 NAS 手動編輯程式碼**。會被下次 deploy 覆蓋,`__version__` 也會錯亂。
- `.env` 的內容絕對不要印到任何使用者或第三方看得到的地方(回覆、commit、PR、log)。
  要確認某個變數存在時用 `grep -c '^VAR_NAME=' .env` 只回傳行數,不用 `cat`。
- `config.toml`、`.env`、`data/` 永遠在 NAS 上才是權威版本。不要從 Mac 蓋過去。
- 改程式碼後**一定更新版本號**:`pyproject.toml` 和 `src/water_meter/__init__.py` 必須一致。
- 動 `.env`、重啟容器、重 build image 前,先問使用者。

## deploy.env

NAS 連線設定,不進 git。從 `deploy.env.example` 複製:

```bash
NAS_SSH=nas                                           # SSH 別名,SSH config 定義
NAS_DIR=/share/Container/water-dashboard                   # NAS 上的專案目錄
NAS_DOCKER=/share/CACHEDEV1_DATA/.qpkg/container-station/bin/docker   # QNAP docker 絕對路徑
DASHBOARD_URL=http://192.168.1.10:8790                   # 內網 URL,用於驗證
```

## 驗證剛 deploy 完的版本

```bash
curl -s http://192.168.1.10:8790/api/version
# {"build_time":"2026-12-18T01:55:03Z","version":"0.4.0"}
```

`version` 對上 `pyproject.toml`、`build_time` 對上剛才 `deploy.sh` 印的那串 → 成功。

## 常見狀況

| 狀況 | 處理 |
|---|---|
| QNAP scp/sftp 關了 | `deploy.sh` 用 `tar | ssh ... tar xf -`,不用 scp |
| 容器 DNS 解析失敗 | `compose.yaml` 已設 `dns: [8.8.8.8, 1.1.1.1]` |
| image 愈堆愈多 | 0.4.0 起 deploy 完自動 prune dangling;其他 repo 的 tagged image 不會動 |
| 要砍整個容器重來 | `ssh nas "cd $NAS_DIR && docker compose down && docker compose up -d --build"` 前**先問** |
| 要看容器 log | Container Station GUI;或 `ssh nas "$NAS_DOCKER logs -f water-web"` |
