#!/usr/bin/env bash
# 把程式碼送到 NAS 並重建容器。NAS 上的 config.toml、data/、.env 不會被覆寫。
set -euo pipefail
cd "$(dirname "$0")"
source deploy.env

ssh "$NAS_SSH" "mkdir -p '$NAS_DIR/data'"
tar czf - --exclude=.venv --exclude=data --exclude=.env --exclude=deploy.env --exclude=.pytest_cache \
    --exclude=__pycache__ --exclude=config.toml \
    Dockerfile compose.yaml pyproject.toml uv.lock README.md src \
  | ssh "$NAS_SSH" "cd '$NAS_DIR' && tar xzf -"
ssh "$NAS_SSH" "cd '$NAS_DIR' && [ -f config.toml ]" || ssh "$NAS_SSH" "cat > '$NAS_DIR/config.toml'" < config.toml
ssh "$NAS_SSH" "cd '$NAS_DIR' && [ -f .env ] || { touch .env && chmod 600 .env; }"
BUILD_TIME=$(date -u +%Y-%m-%dT%H:%M:%SZ)
ssh "$NAS_SSH" "cd '$NAS_DIR' && '$NAS_DOCKER' compose build --build-arg BUILD_TIME='$BUILD_TIME' && '$NAS_DOCKER' compose up -d"
# 清掉這次 build 留下的 <none> 舊映像(別人家的 tagged image 不會動)
ssh "$NAS_SSH" "'$NAS_DOCKER' image prune -f --filter 'dangling=true'" || true
echo "完成:$DASHBOARD_URL  build_time=$BUILD_TIME"
echo "驗證:curl -s $DASHBOARD_URL/api/version"
