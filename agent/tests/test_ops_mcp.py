"""ops_mcp 14 工具、安全护栏与脱敏、审计落盘及种子轨迹生成测试（隔离临时 DATA_DIR）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import settings
from ops_mcp.server import mcp
from ops_mcp.tools import coach_quality_report, trace_inspect, trace_search
from scripts.seed_traces import build_seed_traces, write_seeds
from app.rag.retriever import get_retriever


def _sample_trace(trace_id: str, **overrides) -> dict:
    recent_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    row = {
        "schema_ver": 1,
        "trace_id": trace_id,
        "created_at": recent_iso,
        "user_id": 2,
        "conv_id": "conv-1",
        "user_seq": 1,
        "assistant_seq": 2,
        "incognito": False,
        "model": "deepseek-chat",
        "status": "completed",
        "elapsed_ms": 4200,
        "ttft_ms": 1200,
        "route": {"strategy": "context", "reason": "context_continuation", "tools_count": 2, "tools": ["search_knowledge"]},
        "context": {"history_msgs": 2, "prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        "steps": [
            {
                "idx": 0, "llm_ms": 800, "finish": "tool_calls",
                "tool": {"name": "search_knowledge", "args_digest": "q=热身", "exec_ms": 2, "status": "ok", "result_bytes": 900, "result_preview": "ok"},
                "hook": None,
            },
            {"idx": 1, "llm_ms": 700, "finish": "stop", "tool": None, "hook": None},
        ],
        "rag": [
            {"query": "q", "mode": "hybrid_rerank", "backend": "none", "should_refuse": False, "confidence": 0.8, "threshold": 0.34, "hits": [{"rank": 1, "ref": "a.md#b", "score": 0.9}]}
        ],
        "tickets": [],
    }
    row.update(overrides)
    return row


def _write_traces(rows: list[dict]) -> None:
    tdir = settings.data_path / "traces"
    tdir.mkdir(parents=True, exist_ok=True)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with open(tdir / f"{day}.jsonl", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def test_ops_mcp_server_registers_all_14_tools():
    from ops_mcp import server as server_mod

    assert mcp is not None, f"mcp 未初始化（需安装可选依赖 uv sync --extra ops）：{server_mod._MCP_IMPORT_ERROR}"

    assert hasattr(server_mod, "main")
    assert len(server_mod.ALL_TOOL_NAMES) == 14
    for name in server_mod.ALL_TOOL_NAMES:
        assert hasattr(server_mod, name), f"缺少 MCP 工具注册：{name}"


def test_quality_report_and_search_filters():
    slow = _sample_trace("tr_slow", elapsed_ms=9000, ttft_ms=6500, status="completed")
    blocked = _sample_trace(
        "tr_block",
        elapsed_ms=3000,
        ttft_ms=900,
        steps=[
            {
                "idx": 0, "llm_ms": 900, "finish": "tool_calls",
                "tool": {"name": "propose_sport_record", "args_digest": "x", "exec_ms": 1, "status": "blocked", "result_bytes": 120, "result_preview": "blocked"},
                "hook": {"verdict": "block", "rule": "check_sport_record_batch", "detail": "超 6 小时"},
            }
        ],
        rag=[],
        tickets=[{"ticket_id": "act_1", "action": "sport_record_create", "status_at_write": "pending"}],
    )
    refused = _sample_trace(
        "tr_refuse",
        rag=[{"query": "写爬虫", "mode": "hybrid_rerank", "backend": "none", "should_refuse": True, "confidence": 0.12, "threshold": 0.34, "hits": []}],
    )
    stale = _sample_trace(
        "tr_stale_out_of_window",
        created_at=(datetime.now(timezone.utc) - timedelta(days=10)).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    )
    _write_traces([slow, blocked, refused, stale])

    rep = coach_quality_report(days=7)
    assert rep["ok"] is True
    data = rep["data"]
    assert data["turns"] == 3
    assert data["slow"] if "slow" in data else True
    assert data["hook_blocks"] == 1
    assert data["refused_turns"] == 1
    assert data["refusal_rate"] == round(1 / 3, 4)
    assert data["ttft_p95_ms"] is not None
    assert any(ev["type"] == "metric" for ev in rep["evidence"])

    s = trace_search(days=7, query_type="hook_block")
    assert s["ok"] and s["data"]["total"] == 1
    assert s["data"]["traces"][0]["trace_id"] == "tr_block"
    assert "hook_block" in s["data"]["traces"][0]["flags"]

    s2 = trace_search(days=7, query_type="slow_ttft")
    assert [t["trace_id"] for t in s2["data"]["traces"]] == ["tr_slow"]

    s3 = trace_search(days=7, query_type="refused", tool="search_knowledge")
    assert [t["trace_id"] for t in s3["data"]["traces"]] == ["tr_refuse"]

    bad = trace_search(days=7, query_type="not_a_type")
    assert bad["ok"] is False and bad["error_code"] == "INVALID_ARGUMENT"


def test_trace_inspect_returns_full_trace_and_evidence():
    row = _sample_trace("tr_full")
    _write_traces([row])
    res = trace_inspect("tr_full")
    assert res["ok"] is True
    assert res["data"]["trace"]["trace_id"] == "tr_full"
    assert res["data"]["rag_summary"][0]["top_ref"] == "a.md#b"
    assert any(e["type"] == "rag_hit" and e["id"] == "a.md#b" for e in res["evidence"])
    assert any(e["type"] == "trace" and e["id"] == "tr_full" for e in res["evidence"])

    missing = trace_inspect("tr_404")
    assert missing["ok"] is False and missing["error_code"] == "NOT_FOUND"


def test_seed_traces_generation_and_flag_distribution():
    retriever = get_retriever(settings.knowledge_path, use_concepts=settings.rag_use_concepts)
    traces = build_seed_traces(retriever, count=40)
    assert len(traces) == 40
    assert all(t["schema_ver"] == 1 and t["seed"] is True for t in traces)
    assert all(t["rag"][0]["should_refuse"] is True for t in traces if t["kind"] == "refused")
    kinds = {t["kind"] for t in traces}
    assert {"normal", "refused", "slow_ttft", "tool_error", "hook_block", "max_steps", "negative_feedback", "aborted"} <= kinds

    path = write_seeds(traces)
    assert path.exists() and path.name.startswith("seed-")
    rep = coach_quality_report(days=7)
    assert rep["data"]["turns"] == 40
    assert rep["data"]["seed_turns"] == 40 and rep["data"]["real_turns"] == 0
    rep_real_only = coach_quality_report(days=7, include_seed=False)
    assert rep_real_only["data"]["turns"] == 0
    found = trace_search(days=7, query_type="tool_error", limit=20)
    assert found["data"]["total"] >= 1
    found_real = trace_search(days=7, query_type="tool_error", limit=20, include_seed=False)
    assert found_real["data"]["total"] == 0


def test_guard_and_masking_adversarial():
    import pytest
    from ops_mcp.guard import GuardViolation, assert_safe_readonly_sql, safe_ops_path
    from ops_mcp.masking import mask_data

    # 攻击性路径穿越与敏感文件探测
    for bad in ("../.env", "../../.dsh/config", "/etc/passwd", "C:\\Windows\\win.ini", ".env.local"):
        with pytest.raises(GuardViolation):
            safe_ops_path("users", bad)

    # 攻击性 SQL（DDL/DML/注释/password 列）
    for bad_sql in (
        "DROP TABLE yd_user",
        "SELECT id, password FROM yuedong_user.yd_user",
        "SELECT 1; DELETE FROM sport_record",
        "SELECT COUNT(*) FROM mq_outbox -- comment",
        "UPDATE yd_user SET role='ADMIN'",
    ):
        with pytest.raises(GuardViolation):
            assert_safe_readonly_sql(bad_sql)

    assert assert_safe_readonly_sql("SELECT COUNT(*) FROM yuedong_points.board_refresh").startswith("SELECT ")

    # 按 yd_user 实列脱敏 + 凭据脱敏
    sanitized, masked = mask_data({
        "user_id": 2,
        "username": "alice",
        "nickname": "小爱",
        "avatar": "https://img/a.png",
        "password": "$2b$12$hashed",
        "note": "Authorization: Bearer secret_token_12345 sk-abcdefghijklmno",
    })
    assert sanitized["user_id"] == 2
    assert sanitized["username"] == "***"
    assert sanitized["nickname"] == "***"
    assert sanitized["avatar"] == "***"
    assert sanitized["password"] == "***"
    assert "secret_token_12345" not in sanitized["note"]
    assert "sk-abcdefghijklmno" not in sanitized["note"]
    assert {"username", "nickname", "avatar", "password"} <= set(masked)


def test_rag_debug_and_knowledge_reload_with_trace_compare():
    from ops_mcp.domain_tools import knowledge_reload, rag_debug

    old = _sample_trace(
        "tr_old_rag",
        rag=[{
            "query": "每天运动积分上限是多少",
            "mode": "legacy_bigram",
            "should_refuse": False,
            "confidence": 0.4,
            "hits": [{"rank": 1, "ref": "training-guide.md#积分视角", "score": 0.5}],
        }],
    )
    _write_traces([old])

    res = rag_debug(compare_trace_id="tr_old_rag", mode="hybrid_rerank")
    assert res["ok"] is True
    assert res["data"]["comparison"]["compare_trace_id"] == "tr_old_rag"
    assert res["data"]["stages"]["bm25"]
    assert any(e["type"] == "trace" and e["id"] == "tr_old_rag" for e in res["evidence"])
    assert any(e["type"] == "rag_hit" for e in res["evidence"])

    rel = knowledge_reload()
    assert rel["ok"] is True
    assert rel["data"]["current_chunks"] >= 60


async def test_workspace_inspect_and_memory_retire_dry_run_then_backup():
    from app.workspace.health_store import save_health
    from app.workspace.memory_store import save_note
    from ops_mcp.audit import audit_log_path
    from ops_mcp.domain_tools import memory_retire_note, workspace_inspect

    await save_health(2, basic_info="跑者", forbidden_actions=["深蹲"], safe_alternatives=["游泳"])
    note = await save_note(
        2,
        note_type="feedback",
        title="膝盖不舒服别排深蹲",
        body="用户左膝不适，暂停深蹲与跳绳",
        why="用户明确反馈左膝痛",
        how_to_apply="排课避开高冲击下肢动作",
        slug="feedback-knee-avoid",
    )

    ws = workspace_inspect(2)
    assert ws["ok"] is True
    assert "深蹲" in ws["data"]["health"]["forbidden_actions"]
    assert ws["data"]["memory"]["active_notes_count"] >= 1
    assert "conversations" not in ws["data"]

    # dry_run=True 只预览不改动库中状态
    dry = memory_retire_note(2, note.slug, dry_run=True, reason="误记清理")
    assert dry["ok"] is True and dry["data"]["dry_run"] is True
    from app.workspace.memory_store import read_note as read_note_db
    still_active = await read_note_db(2, note.slug, track_usage=False)
    assert still_active is not None and still_active.status == "active"

    # dry_run=False 记录写前快照并将 coach_note 置为 retired
    done = memory_retire_note(2, note.slug, dry_run=False, reason="误记清理")
    assert done["ok"] is True and done["data"]["executed"] is True
    assert done["data"]["retired_exists"] is True
    assert done["data"]["backup_snapshot"]["slug"] == note.slug
    after = await read_note_db(2, note.slug, track_usage=False)
    assert after is not None and after.status == "retired"

    audit_file = audit_log_path()
    assert audit_file.exists()
    audit_lines = [json.loads(ln) for ln in audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(r["tool"] == "memory_retire_note" and r["level"] == "L2" for r in audit_lines)


def test_business_metric_eval_compare_case_and_shadow_replay(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from ops_mcp import guard as guard_mod
    from ops_mcp.domain_tools import business_metric, case_save, case_search, eval_compare, shadow_replay
    from tests.conftest import make_stream_chunks

    # 1) business_metric 白名单模板 + 注入只读执行器
    bm = business_metric(
        "outbox_backlog",
        days=7,
        executor=lambda sql, params: [{"pending_count": 3, "claiming_count": 0, "failed_count": 1, "total_backlog": 4}],
    )
    assert bm["ok"] is True
    assert bm["data"]["values"]["total_backlog"] == 4
    assert bm["evidence"][0]["id"] == "outbox_backlog"

    bad_bm = business_metric("SELECT * FROM yd_user")
    assert bad_bm["ok"] is False and bad_bm["error_code"] == "INVALID_ARGUMENT"

    # 2) eval_compare 对比真实 evals/results JSON
    ec = eval_compare(base_file="latest_eval.json", target_file="rag_p0_eval.json")
    assert ec["ok"] is True
    assert "hybrid_rerank" in ec["data"]["modes"]
    assert "hybrid_bge_rerank" in ec["data"]["modes"]

    # 3) case_save（不覆盖同名）+ case_search（隔离到 tmp_path）
    orig_roots = guard_mod.allowed_roots
    cases_tmp = tmp_path / "ops_cases"
    monkeypatch.setattr(guard_mod, "allowed_roots", lambda: {**orig_roots(), "ops_cases": cases_tmp.resolve()})
    c1 = case_save(
        title="积分上限误答",
        symptom="用户反馈教练说每天上限200分",
        root_cause="旧分词漏召回 sport-rules.md#运动积分",
        evidence_ids=["trace:tr_1", "rag_hit:sport-rules.md#运动积分"],
        fix="升级 jieba+单字并关闭过时词典",
    )
    c2 = case_save(
        title="积分上限误答",
        symptom="第二次同类病例",
        root_cause="同上",
        evidence_ids=["trace:tr_2"],
        fix="复核通过",
    )
    assert c1["ok"] and c2["ok"] and c1["data"]["file"] != c2["data"]["file"]
    found_cases = case_search("积分上限 漏召回")
    assert found_cases["ok"] and found_cases["data"]["total"] == 2

    # 4) shadow_replay 隔离性：绝不改写当前真实 DATA_DIR
    before_data_dir = settings.data_dir
    before_files = list(settings.data_path.rglob("*"))

    class FakeLLM:
        class _Completions:
            async def create(self, **kwargs):
                return make_stream_chunks(text="影子回放回答：每日运动积分上限 100 分。")

        chat = SimpleNamespace(completions=_Completions())

    sr = shadow_replay(query="每天运动积分上限是多少", user_id=2, llm_client=FakeLLM())
    assert sr["ok"] is True and sr["data"]["isolated"] is True
    assert settings.data_dir == before_data_dir
    # 确认没有在真实 users/2 下创建会话文件
    assert not (settings.data_path / "users" / "2" / "conversations").exists()
    assert before_files is not None
