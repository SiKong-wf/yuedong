# Phase 4：Docker Compose 一键启动实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用一份 Compose 文件和一条命令启动 Agent 多服务栈（PostgreSQL、RabbitMQ、MCP、Memory、Data、Safety、Training、General、Coordinator），服务健康检查、环境外置、可单独重启，并为 CI 提供可重复的构建/测试入口。

**Architecture:** 所有 Python 服务共用 `agent/Dockerfile` 构建的镜像，Compose 用不同 `command` 启动；只有 Coordinator 暴露宿主端口，其余服务只在内部网络。Spring Java 业务服务与 Vue 前端不在本次 Compose 范围内，通过 `GATEWAY_BASE_URL` 指向宿主机或后续接入。

**Tech Stack:** Docker 29、Docker Compose v2、Python 3.11、uv、FastAPI、PostgreSQL 16 + pgvector、RabbitMQ 3-management。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `agent/Dockerfile` | Python 服务统一镜像，含 uv 依赖与项目代码 |
| `agent/.dockerignore` | 排除 `.venv`、测试、模型缓存、归档、日志、`.env` |
| `compose.yaml` | 九个服务 + 两个中间件、健康检查、依赖顺序、卷与网络 |
| `.env.compose.example` | Compose 环境变量模板（密钥留空） |
| `compose-up.bat` / `compose-down.bat` | Windows 一键启动/停止 |
| `scripts/phase4_smoke.py` | 只检查 Compose 健康、就绪、请求 ID 与单服务重启后的健康，不调用 LLM |
| `scripts/ci.sh` | 本地/CI 通用：pytest、compileall、compose config |
| `.github/workflows/agent-ci.yml` | GitHub Actions 示例（Python 测试 + compose config） |
| `README.md` | Compose 一键启动、端口、限制、K8s 兼容说明 |

## Compose 服务与端口

| Compose 服务 | 容器端口 | 宿主端口 | 说明 |
|---|---:|---:|---|
| `postgres` | 5432 | `${POSTGRES_HOST_PORT:-5432}` | pgvector/pgvector:pg16 |
| `rabbitmq` | 5672 / 15672 | `${RABBITMQ_PORT:-5672}` / `${RABBITMQ_MANAGEMENT_PORT:-15672}` | rabbitmq:3-management |
| `mcp` | 8091 | 不暴露 | MCP 工具服务 |
| `memory` | 8092 | 不暴露 | 唯一访问 PG；启动前 alembic |
| `data` | 8093 | 不暴露 | Data Expert |
| `safety` | 8094 | 不暴露 | Safety Expert |
| `training` | 8095 | 不暴露 | Training Expert |
| `general` | 8096 | 不暴露 | General Expert |
| `coordinator` | 8090 | `${COORDINATOR_HOST_PORT:-8090}` | 对外 `/agent/**` |

## 关键设计

- 内部调用使用 Compose DNS：`http://memory:8092`、`http://data:8093` 等。
- `INTERNAL_TOKEN` 由 `.env.compose` 注入所有服务，必须一致。
- `RABBITMQ_ENABLED=true` 时 Memory 走 outbox；否则回退 agent_job。
- 数据卷：`pgdata`、`rabbitmq_data`、`agent_models`、`agent_archive`。
- 健康检查：
  - PG `pg_isready`；
  - RabbitMQ `rabbitmq-diagnostics -q ping`；
  - Memory `GET /ready`；
  - Data/Safety/Training/General `GET /health`；
  - Coordinator `GET /ready`；
  - MCP TCP 8091。
- 依赖顺序：PG/RabbitMQ → Memory → MCP → Data/Safety/Training/General → Coordinator。
- 所有服务 `restart: unless-stopped`，配置全部环境变量，无宿主机代码挂载（K8s 兼容基础）。
- 本次 Compose 不包含 Java 业务服务、Gateway、Vue 前端；Data 的 `GATEWAY_BASE_URL` 默认指向 `host.docker.internal:8080`，Java 不在容器内时数据查询会失败，但健康检查和一般问答不受影响。

---

### Task 0: 建立 Phase 4 分支并确认基线

- [ ] **Step 1: 建分支**

```bash
cd C:/Users/86189/Desktop/yuedong/agent
git checkout master
git pull --ff-only
git checkout -b feature/multi-agent-phase4
.venv/Scripts/python.exe -m pytest -q
```

Expected: `162 passed`。

---

### Task 1: Agent 统一 Docker 镜像

**Files:**
- Create: `agent/Dockerfile`
- Create: `agent/.dockerignore`

- [ ] **Step 1: 新建 `agent/Dockerfile`**

```dockerfile
# syntax=docker/dockerfile:1
# 统一 Python 服务镜像：Coordinator/Memory/Data/Safety/Training/General/MCP 共用，
# 由 Compose 的 command 指定具体 uvicorn 模块。
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# uv 只用于按 uv.lock 安装依赖；运行期不需要 uv 命令
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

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
```

- [ ] **Step 2: 新建 `agent/.dockerignore`**

```text
.venv
.env
.env.*
__pycache__
*.pyc
.pytest_cache
.ruff_cache
data/models
data/archive
logs
tests
eval
.git
.gitignore
```

- [ ] **Step 3: 构建镜像验证**

```bash
cd C:/Users/86189/Desktop/yuedong/agent
docker build -t yuedong-agent:p4 .
```

Expected: 构建成功；镜像内 `python -m alembic --help` 可执行。

- [ ] **Step 4: 提交**

```bash
git add Dockerfile .dockerignore
git commit -m "build: 增加 Agent 多服务统一镜像"
```

---

### Task 2: Compose 栈与健康检查

**Files:**
- Create: `compose.yaml`
- Create: `.env.compose.example`

- [ ] **Step 1: 新建 `.env.compose.example`**

```dotenv
# 复制为 .env.compose 后填写；不要把真实 key 提交
INTERNAL_TOKEN=dev-internal-token

# DeepSeek（不填也能启动；Data/General/Safety/Training 的 LLM 调用会降级）
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash

# PostgreSQL
POSTGRES_USER=yuedong
POSTGRES_PASSWORD=yuedong123
POSTGRES_DB=yuedong_agent
POSTGRES_HOST_PORT=5432

# RabbitMQ
RABBITMQ_PORT=5672
RABBITMQ_MANAGEMENT_PORT=15672
RABBITMQ_ENABLED=true

# 宿主端口（只暴露中间件与 Coordinator）
COORDINATOR_HOST_PORT=8090

# Memory 启动时是否后台入库知识库；首次会下载向量模型，可先 false
KNOWLEDGE_INGEST_ON_STARTUP=false

# Java Gateway（不随本 Compose 启动）；Data 查询业务数据时使用
GATEWAY_BASE_URL=http://host.docker.internal:8080
```

- [ ] **Step 2: 新建 `compose.yaml`**

```yaml
name: yuedong-agent

x-common-env: &common-env
  INTERNAL_TOKEN: ${INTERNAL_TOKEN:-dev-internal-token}
  DEEPSEEK_API_KEY: ${DEEPSEEK_API_KEY:-}
  DEEPSEEK_BASE_URL: ${DEEPSEEK_BASE_URL:-https://api.deepseek.com}
  DEEPSEEK_MODEL: ${DEEPSEEK_MODEL:-deepseek-flash}
  MEMORY_SERVICE_URL: http://memory:8092
  DATA_SERVICE_URL: http://data:8093
  SAFETY_SERVICE_URL: http://safety:8094
  TRAINING_SERVICE_URL: http://training:8095
  GENERAL_SERVICE_URL: http://general:8096
  MCP_URL: http://mcp:8091/mcp
  GATEWAY_BASE_URL: ${GATEWAY_BASE_URL:-http://host.docker.internal:8080}
  RABBITMQ_ENABLED: ${RABBITMQ_ENABLED:-true}
  RABBITMQ_URL: amqp://guest:guest@rabbitmq:5672/
  RABBITMQ_EXCHANGE: agent.events
  RABBITMQ_QUEUE: agent.events.memory
  RABBITMQ_DLQ: agent.events.dlq
  REQUEST_TIMEOUT: "30"

x-agent-service: &agent-service
  image: yuedong-agent:p4
  build:
    context: ./agent
  restart: unless-stopped
  init: true
  networks: [agent-net]
  extra_hosts:
    - "host.docker.internal:host-gateway"

services:
  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_USER: ${POSTGRES_USER:-yuedong}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-yuedong123}
      POSTGRES_DB: ${POSTGRES_DB:-yuedong_agent}
    ports:
      - "${POSTGRES_HOST_PORT:-5432}:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-yuedong} -d ${POSTGRES_DB:-yuedong_agent}"]
      interval: 5s
      timeout: 3s
      retries: 20
    networks: [agent-net]

  rabbitmq:
    image: rabbitmq:3-management
    ports:
      - "${RABBITMQ_PORT:-5672}:5672"
      - "${RABBITMQ_MANAGEMENT_PORT:-15672}:15672"
    volumes:
      - rabbitmq_data:/var/lib/rabbitmq
    healthcheck:
      test: ["CMD", "rabbitmq-diagnostics", "-q", "ping"]
      interval: 10s
      timeout: 5s
      retries: 12
    networks: [agent-net]

  memory:
    <<: *agent-service
    command: >
      sh -c "python -m alembic upgrade head &&
             python -m uvicorn services.memory.main:app --host 0.0.0.0 --port 8092"
    environment:
      <<: *common-env
      SERVICE_NAME: memory
      POSTGRES_HOST: postgres
      POSTGRES_PORT: "5432"
      POSTGRES_USER: ${POSTGRES_USER:-yuedong}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-yuedong123}
      POSTGRES_DATABASE: ${POSTGRES_DB:-yuedong_agent}
      MEMORY_WORKER_ENABLED: "true"
      KNOWLEDGE_INGEST_ON_STARTUP: ${KNOWLEDGE_INGEST_ON_STARTUP:-false}
      ARCHIVE_DIR: /data/archive
      MODEL_DIR: /data/models
    volumes:
      - agent_models:/data/models
      - agent_archive:/data/archive
    depends_on:
      postgres:
        condition: service_healthy
      rabbitmq:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8092/ready', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 30
      start_period: 20s

  mcp:
    <<: *agent-service
    command: ["python", "-m", "app.mcp_server"]
    environment:
      <<: *common-env
      SERVICE_NAME: mcp
      MCP_HOST: 0.0.0.0
      MCP_PORT: "8091"
    depends_on:
      memory:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import socket; s=socket.create_connection(('127.0.0.1',8091),3); s.close()"]
      interval: 10s
      timeout: 5s
      retries: 12

  data:
    <<: *agent-service
    command: ["python", "-m", "uvicorn", "services.data.main:app", "--host", "0.0.0.0", "--port", "8093"]
    environment:
      <<: *common-env
      SERVICE_NAME: data
    depends_on:
      mcp:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8093/health', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 12

  safety:
    <<: *agent-service
    command: ["python", "-m", "uvicorn", "services.safety.main:app", "--host", "0.0.0.0", "--port", "8094"]
    environment:
      <<: *common-env
      SERVICE_NAME: safety
    depends_on:
      memory:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8094/health', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 12

  training:
    <<: *agent-service
    command: ["python", "-m", "uvicorn", "services.training.main:app", "--host", "0.0.0.0", "--port", "8095"]
    environment:
      <<: *common-env
      SERVICE_NAME: training
    depends_on:
      memory:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/health', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 12

  general:
    <<: *agent-service
    command: ["python", "-m", "uvicorn", "services.general.main:app", "--host", "0.0.0.0", "--port", "8096"]
    environment:
      <<: *common-env
      SERVICE_NAME: general
    depends_on:
      memory:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8096/health', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 12

  coordinator:
    <<: *agent-service
    command: ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
    environment:
      <<: *common-env
      SERVICE_NAME: coordinator
    ports:
      - "${COORDINATOR_HOST_PORT:-8090}:8090"
    depends_on:
      memory:
        condition: service_healthy
      data:
        condition: service_healthy
      safety:
        condition: service_healthy
      training:
        condition: service_healthy
      general:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/ready', timeout=5)"]
      interval: 10s
      timeout: 5s
      retries: 20
      start_period: 15s

volumes:
  pgdata:
  rabbitmq_data:
  agent_models:
  agent_archive:

networks:
  agent-net:
    driver: bridge
```

- [ ] **Step 3: 校验 Compose 配置**

```bash
cd C:/Users/86189/Desktop/yuedong
copy .env.compose.example .env.compose
docker compose --env-file .env.compose config >/dev/null
```

Expected: 无报错。

- [ ] **Step 4: 提交**

```bash
git add compose.yaml .env.compose.example
git commit -m "build: 增加 Agent Docker Compose 栈"
```

---

### Task 3: 一键脚本、CI 与 README

**Files:**
- Create: `compose-up.bat`
- Create: `compose-down.bat`
- Create: `scripts/phase4_smoke.py`
- Create: `scripts/ci.sh`
- Create: `.github/workflows/agent-ci.yml`
- Modify: `README.md`

- [ ] **Step 1: 新建 `compose-up.bat`**

```bat
@echo off
setlocal
cd /d %~dp0
if not exist .env.compose copy .env.compose.example .env.compose
docker compose --env-file .env.compose up -d --build
if errorlevel 1 exit /b 1
docker compose --env-file .env.compose ps
echo.
echo Coordinator: http://127.0.0.1:8090
echo RabbitMQ:   http://127.0.0.1:15672 (guest/guest)
endlocal
```

- [ ] **Step 2: 新建 `compose-down.bat`**

```bat
@echo off
setlocal
cd /d %~dp0
if not exist .env.compose (
  echo .env.compose not found
  exit /b 1
)
docker compose --env-file .env.compose down
endlocal
```

- [ ] **Step 3: 新建 `scripts/phase4_smoke.py`**

```python
"""Phase 4 Compose 冒烟：只检查编排健康、就绪、请求 ID 和单服务重启能力。

用法：
  python scripts/phase4_smoke.py
  COORDINATOR_URL=http://127.0.0.1:8090 COMPOSE_ENV=.env.compose \
      python scripts/phase4_smoke.py

不调用 LLM、不创建真实消息。
"""

import json
import os
import subprocess
import sys
import time

import httpx

BASE = os.getenv("COORDINATOR_URL", "http://127.0.0.1:8090")
COMPOSE_ENV = os.getenv("COMPOSE_ENV", ".env.compose")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
failures: list[str] = []


def _check(name: str, response: httpx.Response) -> None:
    print(f"{name}: {response.status_code}")
    if response.status_code != 200:
        failures.append(f"{name} 期望 200，实际 {response.status_code}: {response.text}")


def _compose(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "compose", "--env-file", COMPOSE_ENV, *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def main() -> int:
    health = httpx.get(f"{BASE}/agent/health", timeout=10)
    _check("coordinator agent health", health)
    if health.status_code == 200 and health.json().get("memory") != "UP":
        failures.append(f"memory 非 UP：{health.text}")

    ready = httpx.get(f"{BASE}/ready", timeout=10)
    _check("coordinator ready", ready)

    traced = httpx.get(
        f"{BASE}/health",
        headers={"X-Request-Id": "compose-smoke"},
        timeout=10,
    )
    _check("request id echo", traced)
    if traced.headers.get("X-Request-Id") != "compose-smoke":
        failures.append("X-Request-Id 未回显")

    ps = _compose("ps", "--format", "json")
    if ps.returncode != 0:
        failures.append(f"docker compose ps 失败：{ps.stderr.strip()}")
    else:
        rows = json.loads(ps.stdout or "[]")
        unhealthy = [
            row.get("Service", row.get("Name"))
            for row in rows
            if row.get("State") != "running" or row.get("Health") not in ("healthy", "")
        ]
        if unhealthy:
            failures.append(f"服务未就绪：{unhealthy}")

    restart = _compose("restart", "coordinator")
    if restart.returncode != 0:
        failures.append(f"restart coordinator 失败：{restart.stderr.strip()}")
    else:
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                probe = httpx.get(f"{BASE}/ready", timeout=5)
                if probe.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(2)
        else:
            failures.append("coordinator 重启后 60 秒仍未 ready")

    if failures:
        print("FAIL")
        for item in failures:
            print("-", item)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 新建 `scripts/ci.sh`**

```bash
#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/agent"

.venv/Scripts/python.exe -m pytest -q 2>/dev/null || .venv/bin/python -m pytest -q
.venv/Scripts/python.exe -m compileall -q app services scripts tests 2>/dev/null || \
  .venv/bin/python -m compileall -q app services scripts tests

cd "$ROOT"
if [ ! -f .env.compose ]; then
  cp .env.compose.example .env.compose
fi
docker compose --env-file .env.compose config >/dev/null
echo "CI OK"
```

- [ ] **Step 5: 新建 `.github/workflows/agent-ci.yml`**

```yaml
name: agent-ci

on:
  push:
    paths: ["agent/**", "compose.yaml", ".env.compose.example"]
  pull_request:
    paths: ["agent/**", "compose.yaml", ".env.compose.example"]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v3
      - name: Install dependencies
        working-directory: agent
        run: uv sync --frozen
      - name: Tests
        working-directory: agent
        run: uv run pytest -q
      - name: Compile
        working-directory: agent
        run: uv run python -m compileall -q app services scripts tests
      - name: Compose config
        run: |
          cp .env.compose.example .env.compose
          docker compose --env-file .env.compose config >/dev/null
```

- [ ] **Step 6: 更新 README**

新增“Compose 一键启动”：

```markdown
### Agent 多服务 Compose（Phase 4）

```bash
copy .env.compose.example .env.compose
# 可选：填写 DEEPSEEK_API_KEY；不填可启动，LLM 专家会降级
compose-up.bat
```

或：

```bash
docker compose --env-file .env.compose up -d --build
```

只暴露 Coordinator `8090`、PostgreSQL `5432`、RabbitMQ `5672/15672`；
Memory/Data/Safety/Training/General/MCP 只在 `agent-net` 内部网络。
Java 业务服务与 Vue 前端不在本 Compose 内，`GATEWAY_BASE_URL` 默认指向
`host.docker.internal:8080`，Data 的业务查询需要宿主机 Java Gateway 可用。

验证：

```bash
python agent/scripts/phase4_smoke.py
```

停止：

```bash
compose-down.bat
# 或 docker compose --env-file .env.compose down -v
```
```

K8s 兼容说明：配置全部环境变量、服务无状态、`/health` 与 `/ready` 可用；归档默认本地卷，生产可切 `ARCHIVE_BACKEND=s3`；镜像不依赖宿主机路径。

- [ ] **Step 7: 提交**

```bash
git add compose-up.bat compose-down.bat scripts/phase4_smoke.py scripts/ci.sh .github/workflows/agent-ci.yml README.md
git commit -m "docs: 增加 Compose 一键启动与 CI 入口"
```

---

### Task 4: 干净环境构建与 Compose 验证

- [ ] **Step 1: 选择不冲突的宿主端口**

若本机已有 PG/RabbitMQ/8090，在 `.env.compose` 设置：

```dotenv
POSTGRES_HOST_PORT=55432
RABBITMQ_PORT=55672
RABBITMQ_MANAGEMENT_PORT=55673
COORDINATOR_HOST_PORT=18090
```

- [ ] **Step 2: 干净构建并启动**

```bash
cd C:/Users/86189/Desktop/yuedong
docker compose --env-file .env.compose -p yuedong-agent-p4 down -v --remove-orphans
docker compose --env-file .env.compose -p yuedong-agent-p4 up -d --build
docker compose --env-file .env.compose -p yuedong-agent-p4 ps
```

Expected: 九个容器 running/healthy；Coordinator 健康。

- [ ] **Step 3: 运行 Phase 4 smoke**

```bash
set COORDINATOR_URL=http://127.0.0.1:18090
python agent/scripts/phase4_smoke.py
```

Expected: PASS；重启 coordinator 后仍 ready。

- [ ] **Step 4: 验证单服务重启**

```bash
docker compose --env-file .env.compose -p yuedong-agent-p4 restart memory
curl -s http://127.0.0.1:18090/ready
```

Expected: Memory 重启后 Coordinator ready 恢复 200。

- [ ] **Step 5: 验证禁用 outbox 的降级**

```bash
# 停止 RabbitMQ 后重新创建 memory，设置 RABBITMQ_ENABLED=false
docker compose --env-file .env.compose -p yuedong-agent-p4 stop rabbitmq
```

Expected: Memory `/ready` 仍只依赖 PG；complete 走 agent_job，不因 RabbitMQ 挂掉而无法回答。
（本步骤只验证启动与健康，不调用真实 LLM。）

- [ ] **Step 6: 提交验证记录**

在 README 的 Compose 段落补一句实际验证结果即可，不新增文件：

```bash
git add README.md
git commit -m "docs: 记录 Compose 冒烟验证结果"
```

---

### Task 5: 最终评审、修复与合并

- [ ] **Step 1: 派最终评审**

重点：
- Dockerfile 是否可重复构建、是否包含运行必需文件、是否泄露 `.env`；
- Compose 依赖/健康检查/端口/卷/网络是否正确；
- 只有 Coordinator 对外暴露；内部 URL 与 token 是否一致；
- RabbitMQ 禁用时服务仍可启动；
- 一键脚本、CI、README 与实际行为一致；
- K8s 兼容点（环境变量、health/ready、无宿主机路径）是否成立。

- [ ] **Step 2: 修复并复跑**

```bash
docker compose --env-file .env.compose -p yuedong-agent-p4 up -d --build
python agent/scripts/phase4_smoke.py
cd agent && .venv/Scripts/python.exe -m pytest -q
```

- [ ] **Step 3: 合并**

```bash
cd C:/Users/86189/Desktop/yuedong
git checkout master
git merge --no-ff feature/multi-agent-phase4 -m "合并 Phase 4：Docker Compose 一键启动"
cd agent && .venv/Scripts/python.exe -m pytest -q
git branch -d feature/multi-agent-phase4
```

不自动推送，等用户确认。

---

## 自检

- **覆盖**：镜像、Compose、健康检查、一键脚本、CI、README、验证、合并均有任务。
- **边界**：Java/前端明确不在本 Compose；Data 业务查询依赖宿主机 Gateway，不谎称全链路容器化。
- **无占位符**：文件内容、命令与预期结果均已给出。
- **类型一致**：服务名、端口、内部 URL、环境变量与现有代码 `config.py` 一致。
