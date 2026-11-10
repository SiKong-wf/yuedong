# syntax=docker/dockerfile:1
# 统一 Python 服务镜像：Coordinator/Memory/Data/Safety/Training/General/MCP 共用，
# 由 Compose 的 command 指定具体 uvicorn 模块。
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# uv 只用于按 uv.lock 安装依赖；运行期不需要 uv 命令
COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /uvx /bin/

# 先复制依赖清单，最大化利用 Docker layer cache
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY services ./services
COPY scripts ./scripts
COPY knowledge ./knowledge

# 归档/模型缓存使用命名卷；目录先建好，容器以 root 运行以便本地卷可写
RUN mkdir -p /data/archive /data/models

EXPOSE 8090 8091 8092 8093 8094 8095 8096

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
