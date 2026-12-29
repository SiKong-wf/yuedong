"""yuedong-ops-mcp：stdio MCP 服务（Python，复用 app.*，共 14 个分级工具）。

分级清单（9 个 L0 只读 / 3 个 L1 轻写 / 1 个 L2 审批 / 1 个按参分级 run_eval）：
- L0 只读（9）：coach_quality_report · trace_search · trace_inspect · rag_debug ·
                workspace_inspect · business_metric · service_health · eval_compare · case_search
- L1 轻写（3）：shadow_replay · knowledge_reload · case_save
- L2 审批（1）：memory_retire_note（dry_run=true 预览，dry_run=false 由 Harness tool-policy 审批）
- 按参分级（1）：run_eval（离线 L1 / live=true 归 L2 审批）

运行：`.venv/Scripts/python.exe -m ops_mcp.server`（或 `uv run python -m ops_mcp.server`）。
注意：顶层保持零重依赖，确保 DeepSeek Harness stdio 探测进程快速响应。
"""

from __future__ import annotations

import json
from typing import Any

from .domain_tools import business_metric as _business_metric
from .domain_tools import case_save as _case_save
from .domain_tools import case_search as _case_search
from .domain_tools import eval_compare as _eval_compare
from .domain_tools import knowledge_reload as _knowledge_reload
from .domain_tools import memory_retire_note as _memory_retire_note
from .domain_tools import rag_debug as _rag_debug
from .domain_tools import run_eval as _run_eval
from .domain_tools import service_health as _service_health
from .domain_tools import shadow_replay as _shadow_replay
from .domain_tools import workspace_inspect as _workspace_inspect
from .tools import coach_quality_report as _coach_quality_report
from .tools import trace_inspect as _trace_inspect
from .tools import trace_search as _trace_search

ALL_TOOL_NAMES: tuple[str, ...] = (
    "coach_quality_report",
    "trace_search",
    "trace_inspect",
    "rag_debug",
    "workspace_inspect",
    "business_metric",
    "service_health",
    "eval_compare",
    "run_eval",
    "shadow_replay",
    "knowledge_reload",
    "memory_retire_note",
    "case_search",
    "case_save",
)


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


try:
    try:
        from mcp.server.fastmcp import FastMCP as _McpServer  # mcp 1.x
    except Exception:  # noqa: BLE001 - mcp 2.x 将 FastMCP 更名为 MCPServer
        from mcp.server.mcpserver import MCPServer as _McpServer  # type: ignore

    mcp: Any = _McpServer("yuedong-ops-mcp")

    @mcp.tool()
    def coach_quality_report(days: int = 7, include_seed: bool = True) -> str:
        """[L0] 按时间窗聚合教练质量指标（TTFT p50/p95、耗时、Token、工具错误率、Hook 拦截、拒答率、负反馈率）；拆分 real_turns 与 seed_turns。"""
        return _dump(_coach_quality_report(days, include_seed=include_seed))

    @mcp.tool()
    def trace_search(
        days: int = 7,
        user_id: int | None = None,
        conv_id: str | None = None,
        query_type: str | None = None,
        tool: str | None = None,
        limit: int = 50,
        include_seed: bool = True,
    ) -> str:
        """[L0] 检索轨迹摘要。query_type 可选：slow / slow_ttft / tool_error / hook_block / max_steps / negative_feedback / aborted / ticket_failed / refused / rag_degraded。"""
        return _dump(
            _trace_search(
                days=days,
                user_id=user_id,
                conv_id=conv_id,
                query_type=query_type,
                tool=tool,
                limit=limit,
                include_seed=include_seed,
            )
        )

    @mcp.tool()
    def trace_inspect(trace_id: str) -> str:
        """[L0] 查看单条 trace 全量：步骤耗时、工具状态、Hook 判定、RAG 命中与分数、Token、关联反馈与票据实时状态。"""
        return _dump(_trace_inspect(trace_id))

    @mcp.tool()
    def rag_debug(
        query: str | None = None,
        mode: str | None = None,
        limit: int = 3,
        compare_trace_id: str | None = None,
        use_concepts: bool | None = None,
    ) -> str:
        """[L0] 调试当前检索引擎各阶段分数与绝对置信度，支持 compare_trace_id 对比历史 trace 与当前检索结果差异。"""
        return _dump(
            _rag_debug(
                query=query,
                mode=mode,
                limit=limit,
                compare_trace_id=compare_trace_id,
                use_concepts=use_concepts,
            )
        )

    @mcp.tool()
    def workspace_inspect(user_id: int) -> str:
        """[L0] 只读体检用户沙箱（HEALTH 伤病红线、PLAN 课表、MEMORY 行数、notes 引用计数、健康提案与未决票据；不含会话全文与昵称）。"""
        return _dump(_workspace_inspect(user_id))

    @mcp.tool()
    def business_metric(metric: str, days: int = 7) -> str:
        """[L0] 查询命名只读业务聚合指标模板（active_users / checkin_count / points_issued / order_paid / seckill_sold / coupon_issued / outbox_backlog / purchase_orphan / board_refresh_backlog）。"""
        return _dump(_business_metric(metric, days=days))

    @mcp.tool()
    def service_health(timeout_sec: float = 2.0) -> str:
        """[L0] 探测本地教练（:8090）与各 Java 微服务健康检查接口连通性与响应耗时。"""
        return _dump(_service_health(timeout_sec=timeout_sec))

    @mcp.tool()
    def eval_compare(base_file: str | None = None, target_file: str | None = None) -> str:
        """[L0] 对比 evals/results 下两份评测 JSON 的各检索模式 R@1/R@3/MRR 与拒答指标，自动标出退化项。"""
        return _dump(_eval_compare(base_file=base_file, target_file=target_file))

    @mcp.tool()
    def run_eval(
        rag: bool = True,
        routing: bool = True,
        live: bool = False,
        include_dense: bool = False,
        out_name: str | None = None,
    ) -> str:
        """[L1离线/L2 live] 触发离线 RAG/路由评测（零成本）或 live 端到端评测（live=true 消耗 Token，需审批），写入 evals/results/。"""
        return _dump(
            _run_eval(
                rag=rag,
                routing=routing,
                live=live,
                include_dense=include_dense,
                out_name=out_name,
            )
        )

    @mcp.tool()
    def shadow_replay(
        trace_id: str | None = None,
        query: str | None = None,
        user_id: int = 2,
        routing_strategy: str = "deferred",
        incognito: bool = False,
    ) -> str:
        """[L1] 在临时 DATA_DIR + 隔离网关中重跑历史提问，输出新旧 trace 并排 diff，绝不触碰真实用户沙箱。"""
        return _dump(
            _shadow_replay(
                trace_id=trace_id,
                query=query,
                user_id=user_id,
                routing_strategy=routing_strategy,
                incognito=incognito,
            )
        )

    @mcp.tool()
    def knowledge_reload(use_concepts: bool | None = None) -> str:
        """[L1] 清空 retriever._RETRIEVER_CACHE 强制重建知识检索索引，返回前后切片数变化。"""
        return _dump(_knowledge_reload(use_concepts=use_concepts))

    @mcp.tool()
    def memory_retire_note(
        user_id: int,
        slug: str,
        dry_run: bool = True,
        reason: str = "",
    ) -> str:
        """[L2] 将用户某条活跃手记移入 retired/；dry_run=true 仅预览影响范围，dry_run=false 需审批并在写前备份到 retired/.backup/。"""
        return _dump(
            _memory_retire_note(
                user_id,
                slug,
                dry_run=dry_run,
                reason=reason,
            )
        )

    @mcp.tool()
    def case_search(query: str, limit: int = 10) -> str:
        """[L0] 按症状关键词检索已沉淀的历史诊断病例（agent/ops_cases/*.md）。"""
        return _dump(_case_search(query, limit=limit))

    @mcp.tool()
    def case_save(
        title: str,
        symptom: str,
        root_cause: str,
        evidence_ids: list[str],
        fix: str,
        tags: list[str] | None = None,
    ) -> str:
        """[L1] 将已核验的诊断沉淀为 Markdown 病例写入 agent/ops_cases/（同名自增编号不覆盖）。"""
        return _dump(
            _case_save(
                title=title,
                symptom=symptom,
                root_cause=root_cause,
                evidence_ids=evidence_ids,
                fix=fix,
                tags=tags,
            )
        )

except Exception as _exc:  # noqa: BLE001 - 缺 mcp 依赖时保留可导入的文件工具函数
    mcp = None
    _MCP_IMPORT_ERROR = _exc
else:
    _MCP_IMPORT_ERROR = None


def main() -> None:
    if mcp is None:
        raise SystemExit(
            f"yuedong-ops-mcp 需要可选依赖 mcp（pip install mcp）：{_MCP_IMPORT_ERROR}"
        )
    mcp.run()


if __name__ == "__main__":
    main()
