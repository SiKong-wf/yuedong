"""Trace v1 测试：字段完整、脱敏、incognito 零内容、写失败不影响主流程。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.config import settings
from app.observability.trace import TraceCollector, mask_text, write_trace
from app.workspace.conv_store import list_messages
from tests.conftest import make_stream_chunks
from app.engine.orchestrator import stream_coach_chat


def _read_traces() -> list[dict]:
    rows: list[dict] = []
    tdir = settings.data_path / "traces"
    if not tdir.exists():
        return rows
    for p in sorted(tdir.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def test_mask_text_truncates_and_redacts_secrets():
    masked = mask_text(
        "联系我 13812345678 手机号13987654321方便联系 身份证11010119900101123X请核对 "
        "邮箱 a.b@example.com Bearer abc.def token eyJhbGciOiJIUzI1NiJ9.xxx 跑量120000米",
        240,
    )
    assert "13812345678" not in masked
    assert "13987654321" not in masked
    assert "11010119900101123X" not in masked
    assert "a.b@example.com" not in masked
    assert "eyJhbGciOiJIUzI1NiJ9" not in masked
    assert "跑量120000米" in masked
    long_text = "跑步" * 200
    truncated = mask_text(long_text, 50)
    assert len(truncated) <= 51 and truncated.endswith("…")


def test_trace_collector_schema_and_ticket():
    c = TraceCollector(user_id=2, conv_id="c1", model="deepseek-chat", user_seq=1)
    c.set_route(strategy="context", reason="shop_keyword", tools=["search_knowledge"], shop_mounted=False)
    c.set_context(history_msgs=2, prompt_tokens=10, completion_tokens=5, total_tokens=15)
    c.record_rag("训练前动态热身", {"mode": "bm25", "backend": "none", "indexVersion": "v", "shouldRefuse": False, "confidence": 0.9, "confidenceBasis": "coverage=1;bm25_raw=1", "threshold": 0.34, "chunks": [{"rank": 1, "chunkId": "a.md#b", "score": 0.9}]})
    c.record_ticket("act_1234567890abcdef", "sport_record_create")
    c.record_step(llm_ms=120, finish="tool_calls", usage={"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3})
    d = c.to_dict()
    assert d["schema_ver"] == 1
    assert d["trace_id"].startswith("tr_")
    assert d["route"]["tools_count"] == 1 and d["route"]["strategy"] == "context"
    assert d["rag"][0]["hits"][0]["ref"] == "a.md#b"
    assert d["rag"][0]["threshold_mode"] == "absolute"
    assert d["rag"][0]["max_score"] == 0.9
    assert d["tickets"][0] == {"ticket_id": "act_1234567890abcdef", "action": "sport_record_create", "status_at_write": "pending"}
    assert d["steps"][0]["tool"] is None


async def test_chat_turn_writes_trace_with_rag_and_trace_id(user_identity):
    call_count = {"n": 0}

    class FakeLLM:
        class _Completions:
            async def create(self, **kwargs):
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return make_stream_chunks(
                        tool_calls=[{"name": "search_knowledge", "arguments": '{"query": "训练前动态热身和训练后静态拉伸有什么区别"}'}]
                    )
                return make_stream_chunks(text="动态热身安排在训练前，静态拉伸放在训练后或单独柔韧训练。")

        chat = SimpleNamespace(completions=_Completions())

    done = None
    async for ev in stream_coach_chat(user_identity, "训练前该热身还是拉伸", llm_client=FakeLLM()):
        if ev["event"] == "done":
            done = ev["data"]
    assert done is not None
    trace_id = done["trace_id"]
    assert trace_id.startswith("tr_")

    traces = _read_traces()
    row = next(t for t in traces if t["trace_id"] == trace_id)
    assert row["schema_ver"] == 1
    assert row["user_id"] == 2 and row["conv_id"] == done["conversation_id"]
    assert row["status"] == "completed"
    assert row["model"] == settings.deepseek_model
    assert row["ttft_ms"] is not None and row["elapsed_ms"] >= 0
    assert row["route"]["reason"] and "tools" in row["route"]
    assert row["context"]["total_tokens"] > 0
    assert row["steps"], "至少应有工具步与最终回答步"
    tool_steps = [s for s in row["steps"] if s["tool"]]
    assert tool_steps and tool_steps[0]["tool"]["name"] == "search_knowledge"
    assert tool_steps[0]["tool"]["status"] == "ok"
    assert tool_steps[0]["tool"]["exec_ms"] >= 0
    assert tool_steps[0]["tool"]["args_digest"] and tool_steps[0]["tool"]["result_preview"]
    assert row["rag"] and row["rag"][0]["mode"] == settings.rag_mode
    assert row["rag"][0]["should_refuse"] is False
    assert row["rag"][0]["hits"][0]["ref"].startswith("flexibility-recovery.md#")
    assert row["steps"][-1]["tool"] is None and row["steps"][-1]["finish"] == "stop"

    # traceId 写回 assistant 消息
    msgs = await list_messages(2, done["conversation_id"], limit=10)
    assistant = [m for m in msgs if m["role"] == "assistant"][-1]
    assert assistant["traceId"] == trace_id


async def test_incognito_trace_contains_no_content(user_identity):
    call_count = {"n": 0}

    class FakeLLM:
        class _Completions:
            async def create(self, **kwargs):
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return make_stream_chunks(
                        tool_calls=[{"name": "search_knowledge", "arguments": '{"query": "训练前动态热身和训练后静态拉伸有什么区别"}'}]
                    )
                return make_stream_chunks(text="无痕回答内容")

        chat = SimpleNamespace(completions=_Completions())

    done = None
    async for ev in stream_coach_chat(
        user_identity, "无痕提问：训练前该热身还是拉伸", incognito=True, llm_client=FakeLLM()
    ):
        if ev["event"] == "done":
            done = ev["data"]
    trace_id = done["trace_id"]
    raw_line = next(
        line for p in (settings.data_path / "traces").glob("*.jsonl")
        for line in p.read_text(encoding="utf-8").splitlines()
        if trace_id in line
    )
    row = json.loads(raw_line)
    assert row["incognito"] is True
    assert row["steps"][0]["tool"]["args_digest"] is None
    assert row["steps"][0]["tool"]["result_preview"] is None
    assert row["rag"] and row["rag"][0]["query"] is None and row["rag"][0]["hits"] == []
    assert "无痕提问" not in raw_line
    assert "训练前动态热身" not in raw_line
    # 无痕仍保留计时/用量/状态元数据
    assert row["context"]["total_tokens"] > 0
    assert row["rag"][0]["mode"]


async def test_trace_write_failure_does_not_break_chat(user_identity, tmp_path, monkeypatch):
    # 让 traces 目录指向一个普通文件 → 写入失败只记 warning，不影响主对话链路
    import app.observability.trace as trace_mod

    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(trace_mod, "traces_dir", lambda: blocker)
    assert write_trace({"trace_id": "x"}) is None

    class FakeLLM:
        class _Completions:
            async def create(self, **kwargs):
                return make_stream_chunks(text="正常回答")

        chat = SimpleNamespace(completions=_Completions())

    events = []
    async for ev in stream_coach_chat(user_identity, "你好", llm_client=FakeLLM()):
        events.append(ev["event"])
    assert events[-1] == "done"
