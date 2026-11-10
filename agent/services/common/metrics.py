"""进程内计数器：给 /internal/metrics 与日志提供轻量指标。

在架构中的角色：不引入 Prometheus 依赖，用 Counter 记录按名称+标签聚合的累计次数，
满足本地联调与 smoke 时观察请求量、outbox 处理量等最低需求。

被谁调用：services.common.observability 的 metrics 中间件与各业务代码。
依赖：标准库 json、collections。
"""

import json
from collections import Counter
from typing import Any


class Metrics:
    """进程内计数器集合；标签序列化进 key，快照按名称排序便于比对。"""

    def __init__(self) -> None:
        self._counters: Counter[str] = Counter()

    def inc(self, name: str, labels: dict[str, Any] | None = None, value: int = 1) -> None:
        """计数加一（或指定增量）；标签用排序后的 JSON 拼进 key，保证同标签同 key。"""
        suffix = f"|{json.dumps(labels, sort_keys=True, ensure_ascii=False)}" if labels else ""
        self._counters[name + suffix] += value

    def snapshot(self) -> dict[str, int]:
        """返回当前计数快照（副本），调用方修改不影响内部状态。"""
        return dict(sorted(self._counters.items()))


metrics = Metrics()
