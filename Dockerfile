FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ARG BUILD_TIME=unknown
ENV TZ=Asia/Taipei UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 BUILD_TIME=${BUILD_TIME}
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev
EXPOSE 8790
CMD ["/app/.venv/bin/water-meter", "--config", "/app/config.toml", "run"]
