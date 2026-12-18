# ---------- builder ----------
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev \
 && find /app/.venv -type d \( -name tests -o -name test -o -name 'examples' \) -prune -exec rm -rf {} + \
 && find /app/.venv -type f \( -name '*.pyi' -o -name '*.pyx' -o -name '*.c' -o -name '*.h' -o -name '*.md' -o -name '*.txt' \) -delete \
 && find /app/.venv -type d -name '__pycache__' ! -path '*/water_meter/*' -prune -exec rm -rf {} + 2>/dev/null || true \
 && rm -rf /root/.cache /tmp/*

# ---------- runtime ----------
FROM python:3.12-slim
ARG BUILD_TIME=unknown
ENV TZ=Asia/Taipei PYTHONUNBUFFERED=1 BUILD_TIME=${BUILD_TIME} \
    PATH=/app/.venv/bin:$PATH
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src
EXPOSE 8790
CMD ["/app/.venv/bin/water-meter", "--config", "/app/config.toml", "run"]
