"""Phase 0 端到端冒烟：只经 Coordinator 的 /agent/** 验证会话、记忆、归档与健康检查。

前置条件：Memory Service :8092、MCP :8091、Coordinator :8090 已按顺序启动，数据库已迁移。
使用固定测试用户 999999，不调用 LLM，也不发真实生成请求：只走列表/新建/归档/记忆/健康接口。
归档由 Memory Service 的 worker 异步执行，所以归档查询允许 404（任务还没跑完），脚本只打印
实际状态；其余接口必须 200。脚本结束前软删除创建的会话，避免测试数据留在会话列表里。

用法：`uv run python scripts/phase0_smoke.py`，全部通过时退出码为 0。
"""

import sys

import httpx

BASE = "http://127.0.0.1:8090"
# 测试用户：与 tests/conftest.py 的哨兵用户一致，自动化测试结束后会硬删其数据
HEADERS = {"X-User-Id": "999999"}
TIMEOUT = 10.0

failures: list[str] = []


def _check(name: str, response: httpx.Response, expected: tuple[int, ...] = (200,)) -> None:
    """校验状态码并打印；不中断后续步骤，便于一次看到所有失败项。"""
    ok = response.status_code in expected
    print(f"{name}: {response.status_code}")
    if not ok:
        failures.append(f"{name} 期望 {expected}，实际 {response.status_code}: {response.text}")


def _cleanup(conversation_id: str) -> None:
    """软删除冒烟用会话；真实归档与清理由 Memory Service 的 worker 异步完成。"""
    try:
        response = httpx.delete(
            f"{BASE}/agent/conversations/{conversation_id}", headers=HEADERS, timeout=TIMEOUT,
        )
        print("cleanup", response.status_code)
        if response.status_code != 200:
            failures.append(f"cleanup 失败：{response.status_code} {response.text}")
    except httpx.HTTPError as exc:
        failures.append(f"cleanup 请求失败：{exc}")


def main() -> int:
    conversation_id: str | None = None
    try:
        # 1. 会话列表可用（同时验证 X-User-Id 透传与 Memory Service 连通）
        listed = httpx.get(f"{BASE}/agent/conversations", headers=HEADERS, timeout=TIMEOUT)
        _check("conversations", listed)

        # 2. 新建空会话拿 id，后续归档与清理都围绕它
        created = httpx.post(f"{BASE}/agent/conversations", headers=HEADERS, timeout=TIMEOUT)
        _check("create", created)
        if created.status_code == 200:
            conversation_id = created.json()["id"]
            print("conversation_id", conversation_id)

        # 3. 手动归档只投递任务，返回 jobId；查询可能因 worker 未跑完而 404
        if conversation_id:
            archived = httpx.post(
                f"{BASE}/agent/conversations/{conversation_id}/archive",
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            _check("archive", archived)
            snapshot = httpx.get(
                f"{BASE}/agent/conversations/{conversation_id}/archive",
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            # 归档是异步任务：GET 可能 404（还没有快照），两种情况都算预期
            _check("archive snapshot", snapshot, expected=(200, 404))

        # 4. 长期记忆列表与 forget 预览（预览只召回候选，不删除）
        memories = httpx.get(f"{BASE}/agent/memories", headers=HEADERS, timeout=TIMEOUT)
        _check("memories", memories)

        preview = httpx.post(
            f"{BASE}/agent/memories/forget-preview",
            headers=HEADERS,
            json={"query": "膝盖"},
            timeout=TIMEOUT,
        )
        _check("forget-preview", preview)

        # 5. 健康检查：memory 字段必须是 UP 或 DEGRADED（DOWN 说明 Memory Service 不可用）
        health = httpx.get(f"{BASE}/agent/health", timeout=TIMEOUT)
        _check("health", health)
        if health.status_code == 200:
            body = health.json()
            print("health body", body)
            if body.get("status") not in ("UP", "DEGRADED"):
                failures.append(f"health.status 非法：{body.get('status')}")
            if body.get("memory") not in ("UP", "DEGRADED"):
                failures.append(f"health.memory 非法：{body.get('memory')}")
    finally:
        if conversation_id:
            _cleanup(conversation_id)

    if failures:
        print("FAIL")
        for item in failures:
            print("-", item)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
