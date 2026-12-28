import os

__version__ = "0.4.4"
# 由 Dockerfile 的 ARG BUILD_TIME 注入,供 /api/version 核對是否為剛 deploy 的版本
__build_time__ = os.environ.get("BUILD_TIME", "dev")
