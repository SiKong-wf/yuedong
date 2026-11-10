"""可观测性测试：请求 ID 透传、metrics、health/ready、outbox stats。"""

from services.common.request_context import current_request_id, set_request_id
from services.common.http import ServiceClient


def test_service_client_uses_context_request_id():
    token = set_request_id("req-123")
    try:
        client = ServiceClient("http://memory")
        assert client.headers()["X-Request-Id"] == "req-123"
        assert current_request_id() == "req-123"
    finally:
        from services.common.request_context import reset_request_id
        reset_request_id(token)


def test_metrics_snapshot():
    from services.common.metrics import metrics

    metrics.inc("unit_test_total", {"kind": "demo"})
    snapshot = metrics.snapshot()
    assert any(key.startswith("unit_test_total") for key in snapshot)


def test_memory_health_ready_metrics(memory_client):
    assert memory_client.get("/health").status_code == 200
    ready = memory_client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "UP"
    metrics = memory_client.get("/internal/metrics")
    assert metrics.status_code == 200
    # 指标 key 带标签后缀（name|{labels}），与 test_metrics_snapshot 一致按前缀断言
    assert any(
        key.startswith("http_requests_total")
        for key in metrics.json()["counters"]
    )


def test_outbox_stats(memory_client):
    response = memory_client.get("/internal/outbox/stats")
    assert response.status_code == 200
    assert "counts" in response.json()
