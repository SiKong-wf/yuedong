"""Phase 4 Compose 冒烟：只检查编排健康、就绪、请求 ID 和单服务重启能力。

用法：
  python scripts/phase4_smoke.py
  COORDINATOR_URL=http://127.0.0.1:8090 COMPOSE_ENV=.env.compose \
      COMPOSE_PROJECT=yuedong-agent-p4 python scripts/phase4_smoke.py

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
# 用 -p 启动时（例如验证端口冲突用了自定义 project）smoke 也要带同一个 project
COMPOSE_PROJECT = os.getenv("COMPOSE_PROJECT", "")
# scripts/ 的上一级就是仓库根目录，docker compose 必须在根目录执行才能读到 compose.yaml
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
failures: list[str] = []


def _check(name: str, response: httpx.Response) -> None:
    """记录一次探活结果：非 200 记入失败清单，脚本继续跑完其余检查。"""
    print(f"{name}: {response.status_code}")
    if response.status_code != 200:
        failures.append(f"{name} 期望 200，实际 {response.status_code}: {response.text}")


def _compose(*args: str) -> subprocess.CompletedProcess:
    """在仓库根目录执行 docker compose，统一带上 --env-file 与可选 project。"""
    command = ["docker", "compose", "--env-file", COMPOSE_ENV]
    if COMPOSE_PROJECT:
        command.extend(["-p", COMPOSE_PROJECT])
    command.extend(args)
    return subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _parse_ps(stdout: str) -> list[dict]:
    """兼容两种 `docker compose ps --format json` 输出。

    新版 Compose 直接输出 JSON 数组；旧版按容器逐行输出 JSON 对象。
    先整体解析，失败再逐行解析，仍失败的行记入 failures。
    """
    text = (stdout or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        rows: list[dict] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                failures.append(f"无法解析 docker compose ps 输出：{line}")
        return rows
    if isinstance(data, dict):
        return [data]
    return data if isinstance(data, list) else []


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
        rows = _parse_ps(ps.stdout)
        unhealthy = [
            row.get("Service", row.get("Name"))
            for row in rows
            if row.get("State") != "running"
            or (row.get("Health") or "") not in ("healthy", "")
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
