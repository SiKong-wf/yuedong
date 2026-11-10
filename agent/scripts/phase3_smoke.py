"""Phase 3 冒烟：健康/就绪、请求 ID、metrics、outbox stats、RabbitMQ 可达性。

前置：Memory 8092、Data 8093、Safety 8094、Training 8095、General 8096、
Coordinator 8090 已启动，Memory 进程以 RABBITMQ_ENABLED=true 运行，
RabbitMQ 容器 yuedong-rabbitmq 已启动且开放 5672/15672。
只做只读探活，不调用 LLM、不创建真实消息，不产生费用。
"""

import sys
from pathlib import Path

import httpx

# 直接以脚本方式运行时 sys.path 是 scripts/，补上 agent/ 根目录才能导入 app.config
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings

COORDINATOR = "http://127.0.0.1:8090"
INTERNAL_HEADERS = {"X-Internal-Token": settings.internal_token}
TIMEOUT = 10.0

failures: list[str] = []


def _check(name: str, response: httpx.Response) -> None:
    """记录一次探活结果：非 200 记入失败清单，保证脚本继续跑完其余检查。"""
    print(f"{name}: {response.status_code}")
    if response.status_code != 200:
        failures.append(f"{name} 期望 200，实际 {response.status_code}: {response.text}")


def main() -> int:
    try:
        # 五个内部服务：/health 只表示进程存活，/ready 才验证依赖
        for name, port in (("memory", 8092), ("data", 8093), ("safety", 8094),
                           ("training", 8095), ("general", 8096)):
            _check(f"{name} health", httpx.get(f"http://127.0.0.1:{port}/health", timeout=TIMEOUT))
            _check(f"{name} ready", httpx.get(f"http://127.0.0.1:{port}/ready", timeout=TIMEOUT))

        # Coordinator 健康：status 为 UP/DEGRADED，memory 子项必须为 UP
        health = httpx.get(f"{COORDINATOR}/agent/health", timeout=TIMEOUT)
        _check("coordinator health", health)
        if health.status_code == 200 and health.json().get("memory") != "UP":
            failures.append(f"memory 非 UP：{health.text}")

        # Coordinator 就绪：内部会再探一次 Memory Service
        ready = httpx.get(f"{COORDINATOR}/ready", timeout=TIMEOUT)
        _check("coordinator ready", ready)

        # 请求 ID 透传：上游带 X-Request-Id 时响应头必须原样回显
        traced = httpx.get(f"{COORDINATOR}/health", headers={"X-Request-Id": "smoke-req-1"}, timeout=TIMEOUT)
        _check("request id echo", traced)
        if traced.headers.get("X-Request-Id") != "smoke-req-1":
            failures.append("X-Request-Id 未回显")

        # 指标：计数器 key 形如 http_requests_total|{json 标签}，按前缀判断
        metrics = httpx.get("http://127.0.0.1:8092/internal/metrics", headers=INTERNAL_HEADERS, timeout=TIMEOUT)
        _check("metrics", metrics)
        if metrics.status_code == 200:
            counters = metrics.json().get("counters", {})
            if not any(key.startswith("http_requests_total") for key in counters):
                failures.append("metrics 缺少 http_requests_total")

        # outbox 积压：按状态计数，publisher 正常推进时 pending 不应长期增长
        stats = httpx.get("http://127.0.0.1:8092/internal/outbox/stats", headers=INTERNAL_HEADERS, timeout=TIMEOUT)
        _check("outbox stats", stats)
        if stats.status_code == 200 and "counts" not in stats.json():
            failures.append("outbox stats 缺少 counts")

        # RabbitMQ 管理端：确认 broker 真正可用（默认 guest/guest 仅限本机）
        rabbit = httpx.get("http://127.0.0.1:15672/api/overview", auth=("guest", "guest"), timeout=TIMEOUT)
        print("rabbitmq management:", rabbit.status_code)
        if rabbit.status_code != 200:
            failures.append(f"RabbitMQ management 不可用：{rabbit.status_code}")
    except httpx.HTTPError as exc:
        # 服务未启动时给出可读失败原因，而不是抛整段 traceback
        failures.append(f"HTTP 请求失败：{exc}")

    if failures:
        print("FAIL")
        for item in failures:
            print("-", item)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
