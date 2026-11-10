"""Phase 1 冒烟：只检查服务健康与会话接口，不调用 LLM、不产生费用。

前置：Memory 8092、Data 8093、General 8096、Coordinator 8090 已启动，数据库已迁移。
脚本使用测试用户 999999 新建并删除一个空会话；路由行为由单元测试覆盖。
"""

import sys
from pathlib import Path

import httpx

# 直接以脚本方式运行时 sys.path 是 scripts/，补上 agent/ 根目录才能导入 app.config
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings

COORDINATOR = "http://127.0.0.1:8090"
HEADERS = {"X-User-Id": "999999"}
INTERNAL_HEADERS = {"X-Internal-Token": settings.internal_token}
TIMEOUT = 10.0

failures: list[str] = []


def _check(name: str, response: httpx.Response) -> None:
    print(f"{name}: {response.status_code}")
    if response.status_code != 200:
        failures.append(f"{name} 期望 200，实际 {response.status_code}: {response.text}")


def _service_health(name: str, url: str) -> None:
    """内部服务健康检查必须带 token。"""
    response = httpx.get(url, headers=INTERNAL_HEADERS, timeout=TIMEOUT)
    _check(name, response)
    if response.status_code == 200 and response.json().get("service") != name:
        failures.append(f"{name} 健康检查 service 字段不匹配：{response.text}")


def main() -> int:
    conversation_id: str | None = None
    try:
        _service_health("memory", "http://127.0.0.1:8092/internal/health")
        _service_health("data", "http://127.0.0.1:8093/internal/health")
        _service_health("general", "http://127.0.0.1:8096/internal/health")

        health = httpx.get(f"{COORDINATOR}/agent/health", timeout=TIMEOUT)
        _check("coordinator health", health)
        if health.status_code == 200:
            body = health.json()
            print("health body", body)
            if body.get("memory") != "UP":
                failures.append(f"memory 非 UP：{body.get('memory')}")

        created = httpx.post(
            f"{COORDINATOR}/agent/conversations",
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        _check("create conversation", created)
        if created.status_code == 200:
            conversation_id = created.json()["id"]
            print("conversation_id", conversation_id)
    finally:
        if conversation_id:
            deleted = httpx.delete(
                f"{COORDINATOR}/agent/conversations/{conversation_id}",
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            _check("cleanup conversation", deleted)

    if failures:
        print("FAIL")
        for item in failures:
            print("-", item)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
