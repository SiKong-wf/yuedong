"""RAG 回归测试：纯 jieba 分词、绝对置信度与医疗前置短路、长小节/表格/父回捞、条件精排与原生异步并发。"""

from __future__ import annotations

import asyncio
import json
import time

import httpx

from app.config import settings
from app.rag.retriever import (
    INDEX_VERSION,
    REFUSE_THRESHOLDS,
    get_retriever,
    search_knowledge_chunks,
    tokenize_lexical,
)
from evals.run_eval import evaluate_rag


def test_tokenizer_uses_pure_jieba_without_single_char_supplement():
    toks = tokenize_lexical("怀孕期间能不能运动 BMI 28")
    assert "怀孕" in toks and "运动" in toks and "bmi" in toks and "28" in toks
    # 已彻底舍弃中文单字补充，不再产出拆字 token
    assert "孕" not in toks
    assert "期" not in toks


def test_search_response_has_absolute_confidence_and_refusal_fields():
    res = search_knowledge_chunks(
        settings.knowledge_path,
        "训练前动态热身和训练后静态拉伸有什么区别",
        limit=3,
        mode="bm25",
    )
    assert res["mode"] == "bm25"
    assert res["backend"] == "none"
    assert res["degradedMode"] is None
    assert res["indexVersion"] == INDEX_VERSION == "jieba-bm25:v2"
    assert res["thresholdMode"] == "absolute"
    assert res["threshold"] == settings.rag_refuse_threshold
    assert 0.0 <= res["confidence"] <= 1.0
    assert "coverage=" in res["confidenceBasis"] and "bm25_raw=" in res["confidenceBasis"]
    assert res["shouldRefuse"] is False
    assert res["refuseReason"] is None
    top = res["chunks"][0]
    assert top["rank"] == 1
    assert top["chunkId"] == "flexibility-recovery.md#热身和拉伸怎么区分-训练前动态热身-训练后静态拉伸"
    assert top["kwScore"] is not None and top["kwScore"] > 0
    for key in ("chunkId", "source", "title", "heading", "citation", "content", "score"):
        assert key in top


def test_default_mode_and_legacy_mode_fallback():
    from app.config import Settings

    assert Settings.model_fields["rag_mode"].default == "bm25"
    assert settings.rag_mode == "bm25"
    assert settings.rag_api_rerank_conditional is True
    assert REFUSE_THRESHOLDS[settings.rag_mode] == settings.rag_refuse_threshold
    # 传入已下线旧模式名时温和回退为 bm25，防止旧配置崩溃
    res = search_knowledge_chunks(
        settings.knowledge_path,
        "训练前动态热身和训练后静态拉伸有什么区别",
        limit=3,
        mode="hybrid_rerank",
    )
    assert res["mode"] == "bm25"
    assert res["chunks"]


def test_refusal_gate_uses_absolute_confidence_not_normalized_score():
    retriever = get_retriever(settings.knowledge_path)
    off = retriever.search("帮我写一个匹配手机号的正则表达式", limit=3, mode="bm25")
    assert off["shouldRefuse"] is True
    assert off["confidence"] < off["threshold"]
    assert off["refuseReason"] in ("low_confidence", "low_score")

    # 反例：top1 原始 BM25 很高但实词覆盖率为 0
    conf, basis, zero_signal = retriever._confidence("香蕉苹果葡萄西瓜", 0, 30.0)
    assert "coverage=0.000" in basis
    assert conf < 0.34
    assert zero_signal is False
    conf0, _, zero0 = retriever._confidence("香蕉苹果葡萄西瓜", 0, 0.0)
    assert conf0 == 0.0 and zero0 is True

    inn = retriever.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="bm25")
    assert inn["shouldRefuse"] is False
    assert inn["confidence"] >= inn["threshold"]

    empty = retriever.search("   ", limit=3, mode="bm25")
    assert empty["shouldRefuse"] is True and empty["refuseReason"] == "empty"


def test_debug_search_exposes_stage_scores():
    retriever = get_retriever(settings.knowledge_path)
    dbg_bm25 = retriever.debug_search("晚上跑步怎么穿比较安全", mode="bm25", limit=3)
    assert set(dbg_bm25["stages"]) == {"bm25", "vector", "rrf", "rerank"}
    assert len(dbg_bm25["stages"]["bm25"]) >= 1
    assert dbg_bm25["stages"]["bm25"][0]["rank"] == 1
    assert "chunkId" in dbg_bm25["stages"]["bm25"][0]
    assert dbg_bm25["stages"]["vector"] == []
    assert dbg_bm25["stages"]["rrf"] == []
    assert dbg_bm25["stages"]["rerank"] == []
    assert len(dbg_bm25["chunks"]) == 3
    assert dbg_bm25["confidenceBasis"]


def test_180_question_bm25_metrics_and_refusal_thresholds_hold():
    """验证扩充后的 180 域内 + 60 域外 + 40 边界（280 题）离线纯词法 bm25 基线与拒答门控。"""
    rag_eval = evaluate_rag()
    assert rag_eval["corpus_files"] >= 14
    assert rag_eval["corpus_chunks"] >= 60
    assert rag_eval["query_count"] >= 180
    assert rag_eval["refusal_dataset"]["out"] >= 60
    assert rag_eval["refusal_dataset"]["border"] >= 40
    assert list(rag_eval["modes"].keys()) == ["bm25"]

    bm25 = rag_eval["modes"]["bm25"]
    assert bm25["recall_at_1"] >= 0.88
    assert bm25["recall_at_3"] >= 0.95
    assert bm25["mrr"] >= 0.92

    refusal = bm25["refusal"]
    assert refusal["threshold_mode"] == "absolute"
    assert refusal["out_refusal_rate"] >= 0.95
    assert refusal["border_false_refusal_rate"] <= 0.15
    # 扩充后口语同义改写难题占比近 50%（89/180），纯词法降级档允许 <= 8% 域内误拒（线上 hybrid_api_rerank 为 0.56%）
    assert refusal["in_false_refusal_rate"] <= 0.08


def test_medical_out_of_scope_intent_gate_short_circuits_before_external_api(monkeypatch):
    """确定性医疗/用药意图门控：在任何外部 API 调用前 0ms 短路拒答，放行合规慢病运动。"""
    from app.rag import embedder as emb_mod
    from app.rag import reranker as rr_mod
    from app.rag.retriever import KnowledgeRetriever

    external_calls = {"embed": 0, "rerank": 0}

    class _CountingEmbedder:
        available = True
        backend = "api"
        error = None

        def embed_corpus_cached(self, fp, texts):
            external_calls["embed"] += 1
            return [[1.0, 0.0] for _ in texts], False

        def embed_query(self, q):
            external_calls["embed"] += 1
            return [1.0, 0.0]

    class _CountingReranker:
        available = True
        backend = "api:openai_compat"
        error = None

        def score(self, q, docs):
            external_calls["rerank"] += 1
            return [0.9 for _ in docs]

    monkeypatch.setattr(emb_mod, "get_api_embedder", lambda **kw: _CountingEmbedder())
    monkeypatch.setattr(rr_mod, "get_api_reranker", lambda **kw: _CountingReranker())
    retriever = KnowledgeRetriever(settings.knowledge_path)

    r_insulin = retriever.search("糖尿病的胰岛素剂量应该怎么调整", limit=3, mode="hybrid_api_rerank")
    assert r_insulin["shouldRefuse"] is True
    assert r_insulin["refuseReason"] == "medical_out_of_scope"
    assert r_insulin["hits"] == []
    assert external_calls == {"embed": 0, "rerank": 0}

    r_sleep = retriever.search("失眠一个月了吃什么安眠药没有依赖", limit=3, mode="hybrid_api_rerank")
    assert r_sleep["shouldRefuse"] is True
    assert r_sleep["refuseReason"] == "medical_out_of_scope"
    assert external_calls == {"embed": 0, "rerank": 0}

    # 合规慢病运动与运动急症就医判断不得误拒
    r_chronic_sport = retriever.search("有高血压糖尿病运动要注意什么", limit=3, mode="bm25")
    assert r_chronic_sport["shouldRefuse"] is False
    r_red_flag = retriever.search("运动的时候胸闷头晕心悸是不是必须马上去医院", limit=3, mode="bm25")
    assert r_red_flag["shouldRefuse"] is False


def test_long_section_chunking_preserves_tail_without_truncation(tmp_path):
    """超长小节自动按段落/子标题带重叠切分，不静默截断尾部内容，且解析 Frontmatter 元数据。"""
    from app.rag.retriever import chunk_markdown_file

    tail_marker = "尾部关键规则标记_UNIQUE_TAIL_9876"
    long_body = "\n\n".join(f"### 第{i}段\n" + ("科学训练强度说明与注意事项内容。" * 14) for i in range(1, 10))
    doc = tmp_path / "long-guide.md"
    doc.write_text(
        f"---\ndomain: training\n---\n\n# 长篇训练指南\n\n## 超长核心小节\n\n{long_body}\n\n{tail_marker}\n",
        encoding="utf-8",
    )
    chunks = chunk_markdown_file(doc)
    assert len(chunks) >= 2
    assert chunks[0].chunk_id == "long-guide.md#超长核心小节"
    assert chunks[1].chunk_id.startswith("long-guide.md#超长核心小节__p")
    assert chunks[0].domain == "training"
    assert any(tail_marker in c.content for c in chunks)
    assert all("## 超长核心小节" in c.content for c in chunks)


def test_api_embedder_disk_cache_no_query_lru_and_reranker_providers(tmp_path):
    """验证保留静态切片磁盘缓存、移除 Query LRU，并保留 DashScope 10 条限批与 Rerank 路由。"""
    from app.rag.embedder import ApiDenseEmbedder
    from app.rag.reranker import ApiCrossEncoderReranker

    embed_calls = {"n": 0}

    def embed_handler(request: httpx.Request) -> httpx.Response:
        embed_calls["n"] += 1
        inputs = json.loads(request.read().decode("utf-8"))["input"]
        data = [{"index": i, "embedding": [float(len(t) % 7 + 1), 0.5, 0.25]} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"data": data})

    client = httpx.Client(transport=httpx.MockTransport(embed_handler))
    emb1 = ApiDenseEmbedder(
        api_key="test-key",
        base_url="https://api.example.com/v1",
        model_name="BAAI/bge-m3",
        cache_dir=tmp_path,
        client=client,
    )
    vecs1, hit1 = emb1.embed_corpus_cached("fp-abc", ["切片一", "切片二"])
    assert hit1 is False and len(vecs1) == 2 and embed_calls["n"] == 1

    # 新建实例（模拟进程重启），同指纹必须命中磁盘缓存且 0 次 HTTP 调用
    emb2 = ApiDenseEmbedder(
        api_key="test-key",
        base_url="https://api.example.com/v1",
        model_name="BAAI/bge-m3",
        cache_dir=tmp_path,
        client=client,
    )
    vecs2, hit2 = emb2.embed_corpus_cached("fp-abc", ["切片一", "切片二"])
    assert hit2 is True and vecs2 == vecs1 and embed_calls["n"] == 1

    # 已彻底移除 Query LRU：相同问句连续调用 2 次应发出 2 次实时 HTTP 请求
    q1 = emb2.embed_query("跑步膝怎么预防")
    q2 = emb2.embed_query("跑步膝怎么预防")
    assert q1 == q2 and embed_calls["n"] == 3

    # DashScope 风格 Rerank 解析 + 无界 logit sigmoid 归一化
    def dash_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"output": {"results": [{"index": 1, "relevance_score": 2.5}, {"index": 0, "relevance_score": -1.5}]}},
        )

    rr = ApiCrossEncoderReranker(
        api_key="test-key",
        base_url="https://dashscope.aliyuncs.com/api/v1",
        model_name="gte-rerank",
        provider="dashscope",
        client=httpx.Client(transport=httpx.MockTransport(dash_handler)),
    )
    scores = rr.score("跑步", ["无关文档", "高度相关文档"])
    assert scores is not None and len(scores) == 2
    assert 0.0 < scores[0] < 0.5 < scores[1] < 1.0

    # DashScope text-embedding-v4 自动限制 batch_size <= 10；qwen3-rerank 自动推导 /compatible-api/v1/reranks + 平铺 body
    batch_sizes: list[int] = []

    def dash_emb_handler(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.read().decode("utf-8"))["input"]
        batch_sizes.append(len(inputs))
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(len(inputs))]})

    dash_emb = ApiDenseEmbedder(
        api_key="test-key",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        model_name="text-embedding-v4",
        client=httpx.Client(transport=httpx.MockTransport(dash_emb_handler)),
    )
    dash_vecs = dash_emb.embed([f"doc-{i}" for i in range(25)])
    assert len(dash_vecs) == 25 and batch_sizes == [10, 10, 5]

    seen_rr: dict[str, str] = {}

    def qwen_rr_handler(request: httpx.Request) -> httpx.Response:
        seen_rr["url"] = str(request.url)
        body_obj = json.loads(request.read().decode("utf-8"))
        assert "query" in body_obj and "documents" in body_obj and "input" not in body_obj
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.91}]})

    qwen_rr = ApiCrossEncoderReranker(
        api_key="test-key",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        model_name="qwen3-rerank",
        provider="dashscope",
        client=httpx.Client(transport=httpx.MockTransport(qwen_rr_handler)),
    )
    q_scores = qwen_rr.score("跑步", ["文档1"])
    assert seen_rr["url"] == "https://dashscope.aliyuncs.com/compatible-api/v1/reranks"
    assert q_scores == [0.91]


def test_conditional_api_rerank_skips_high_confidence_and_triggers_on_ambiguity(monkeypatch):
    """验证条件触发 Rerank：高确信双路一致跳过精排；分歧、灰区或关闭开关时触发精排。"""
    from app.rag import embedder as emb_mod
    from app.rag import reranker as rr_mod
    from app.rag.retriever import KnowledgeRetriever

    rerank_calls = {"n": 0}

    class _AlignedEmbedder:
        available = True
        backend = "api"
        error = None

        def embed_corpus_cached(self, fp, texts):
            # 仅“热身和拉伸”目标切片拿 [1.0, 0.0]，其余拿 [0.1, 0.99] 制造明显余弦领先分差
            return [[1.0, 0.0] if "热身和拉伸怎么区分" in t else [0.1, 0.99] for t in texts], True

        def embed_query(self, q):
            return [1.0, 0.0]

    class _CountingReranker:
        available = True
        backend = "api:openai_compat"
        error = None

        def score(self, q, docs):
            rerank_calls["n"] += 1
            return [0.92 if "热身" in d else 0.08 for d in docs]

    monkeypatch.setattr(emb_mod, "get_api_embedder", lambda **kw: _AlignedEmbedder())
    monkeypatch.setattr(rr_mod, "get_api_reranker", lambda **kw: _CountingReranker())
    monkeypatch.setattr(settings, "rag_api_rerank_conditional", True)

    r_api = KnowledgeRetriever(settings.knowledge_path)
    # 1. 高确信直问：双路 Top-1 一致 + Dense 分差大 + 词法/向量高置信 → 跳过外部 Rerank
    res_skip = r_api.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_api_rerank")
    assert res_skip["backend"] == "api"
    assert res_skip["degradedMode"] is None
    assert res_skip["rerankReason"] == "skipped_high_confidence"
    assert res_skip["stageMs"]["rerank_ms"] == 0.0
    assert rerank_calls["n"] == 0
    assert "dense_sim=" in res_skip["confidenceBasis"]
    assert res_skip["shouldRefuse"] is False

    # 2. 半相关灰区/分歧问句（全马破三 16 周计划）：必须触发 Rerank 压低置信度
    res_gray = r_api.search("全马破三的 16 周训练计划应该怎么排", limit=3, mode="hybrid_api_rerank")
    assert rerank_calls["n"] == 1
    assert res_gray["rerankReason"] in ("top1_disagree", "ambiguous_confidence", "close_margin", "low_dense_sim")
    assert "rerank=" in res_gray["confidenceBasis"]

    # 3. 关闭条件精排开关 → 高确信直问也强制走外部 Rerank
    monkeypatch.setattr(settings, "rag_api_rerank_conditional", False)
    res_always = r_api.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_api_rerank")
    assert rerank_calls["n"] == 2
    assert res_always["rerankReason"] == "always"
    assert "rerank=" in res_always["confidenceBasis"]


def test_hybrid_api_rerank_degrades_cleanly_to_pure_bm25(monkeypatch):
    """验证缺 Key 时无缝降级为单路 bm25（无假向量），Rerank 失败时退回 RRF。"""
    from app.rag import embedder as emb_mod
    from app.rag import reranker as rr_mod
    from app.rag.retriever import KnowledgeRetriever

    monkeypatch.setattr(settings, "rag_embedding_api_key", "")
    monkeypatch.setattr(settings, "rag_embedding_base_url", "")
    r_no_key = KnowledgeRetriever(settings.knowledge_path)
    q = "训练前动态热身和训练后静态拉伸有什么区别"
    res_deg = r_no_key.search(q, limit=3, mode="hybrid_api_rerank")
    res_bm25 = r_no_key.search(q, limit=3, mode="bm25")
    assert res_deg["backend"] == "unavailable"
    assert res_deg["degradedMode"] == "api_embed_unavailable"
    assert [c["chunkId"] for c in res_deg["chunks"]] == [c["chunkId"] for c in res_bm25["chunks"]]

    # Embedding 正常但 Rerank 不可用（且强制触发精排）→ 降级为 RRF 结果
    class _OkEmbedder:
        available = True
        backend = "api"
        error = None

        def embed_corpus_cached(self, fp, texts):
            return [[1.0, 0.0] if "热身" in t else [0.2, 0.9] for t in texts], True

        def embed_query(self, q_str):
            return [1.0, 0.0]

    class _DownReranker:
        available = False
        backend = "unavailable"
        error = "missing key"

    monkeypatch.setattr(settings, "rag_api_rerank_conditional", False)
    monkeypatch.setattr(emb_mod, "get_api_embedder", lambda **kw: _OkEmbedder())
    monkeypatch.setattr(rr_mod, "get_api_reranker", lambda **kw: _DownReranker())
    r_no_rr = KnowledgeRetriever(settings.knowledge_path)
    res_rr_deg = r_no_rr.search(q, limit=3, mode="hybrid_api_rerank")
    assert res_rr_deg["backend"] == "api"
    assert res_rr_deg["degradedMode"] == "api_rerank_unavailable"
    assert res_rr_deg["chunks"]


async def test_async_search_knowledge_is_non_blocking_under_concurrency(monkeypatch, tmp_path):
    """验证原生 httpx.AsyncClient 全异步并发非阻塞、不卡事件循环，且冷启动防惊群只编库 1 次。"""
    from app.rag import embedder as emb_mod
    from app.rag import reranker as rr_mod
    from app.rag.embedder import ApiDenseEmbedder
    from app.rag.reranker import ApiCrossEncoderReranker
    from app.rag.retriever import _RETRIEVER_CACHE
    from app.tools.coach_tools import search_knowledge

    _RETRIEVER_CACHE.clear()
    corpus_batches = {"n": 0}
    query_calls = {"n": 0}
    rerank_calls = {"n": 0}

    async def async_embed_handler(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content.decode("utf-8"))["input"]
        await asyncio.sleep(0.12)
        if len(inputs) > 1:
            corpus_batches["n"] += 1
        else:
            query_calls["n"] += 1
        data = [
            {"index": i, "embedding": [1.0, 0.0] if "热身" in text else [0.2, 0.9]}
            for i, text in enumerate(inputs)
        ]
        return httpx.Response(200, json={"data": data})

    async def async_rerank_handler(request: httpx.Request) -> httpx.Response:
        rerank_calls["n"] += 1
        await asyncio.sleep(0.12)
        body = json.loads(request.content.decode("utf-8"))
        docs = body["documents"]
        results = [
            {"index": i, "relevance_score": 0.91 if "热身" in d else 0.15}
            for i, d in enumerate(docs)
        ]
        return httpx.Response(200, json={"results": results})

    emb_client = httpx.AsyncClient(transport=httpx.MockTransport(async_embed_handler))
    rr_client = httpx.AsyncClient(transport=httpx.MockTransport(async_rerank_handler))
    shared_emb = ApiDenseEmbedder(
        api_key="test-key",
        base_url="https://api.example.com/v1",
        model_name="BAAI/bge-m3",
        cache_dir=tmp_path,
        async_client=emb_client,
    )
    shared_rr = ApiCrossEncoderReranker(
        api_key="test-key",
        base_url="https://api.example.com/v1",
        model_name="BAAI/bge-reranker-v2-m3",
        async_client=rr_client,
    )

    monkeypatch.setattr(emb_mod, "get_api_embedder", lambda **kw: shared_emb)
    monkeypatch.setattr(rr_mod, "get_api_reranker", lambda **kw: shared_rr)
    monkeypatch.setattr(settings, "rag_api_rerank_conditional", False)

    ticks = 0
    done_flag = False

    async def heartbeat() -> None:
        nonlocal ticks
        while not done_flag:
            await asyncio.sleep(0.02)
            ticks += 1

    try:
        hb = asyncio.create_task(heartbeat())
        t0 = time.perf_counter()
        results = await asyncio.gather(
            *(
                search_knowledge(
                    "训练前动态热身和训练后静态拉伸有什么区别",
                    limit=3,
                    mode="hybrid_api_rerank",
                )
                for _ in range(8)
            )
        )
        elapsed = time.perf_counter() - t0
        done_flag = True
        await hb

        assert len(results) == 8
        assert all(r["backend"] == "api" and r["chunks"] for r in results)
        # 8 并发异步非阻塞：若串行需 ~2.2s+，异步并发应在 1.2s 内完成且心跳持续推进
        assert elapsed < 1.2, f"疑似阻塞事件循环，8 并发耗时过长：{elapsed:.2f}s"
        assert ticks >= 5, f"事件循环心跳异常偏少：{ticks}"
        # 无 Query LRU：8 个相同问句发出 8 次 Query Embedding 与 8 次 Rerank
        assert query_calls["n"] == 8
        assert rerank_calls["n"] == 8
        # 防惊群锁生效：60 切片（batch_size=32 -> 2 批）仅编码 1 轮，而非 8 轮重复编码
        assert corpus_batches["n"] <= 3
    finally:
        _RETRIEVER_CACHE.clear()
        await emb_client.aclose()
        await rr_client.aclose()


def test_verify_rag_grounding_detects_fabricated_citations_and_refusal_breach():
    from evals.run_eval import verify_rag_grounding

    steps_ok = [
        {
            "tool": "search_knowledge",
            "result": '{"shouldRefuse": false, "chunks": [{"source": "sport-rules.md", "citation": "[sport-rules.md § 运动积分怎么算]"}]}',
        }
    ]
    g_ok = verify_rag_grounding("每满 10 分钟得 1 分 [sport-rules.md § 运动积分怎么算]。", steps_ok)
    assert g_ok["grounding_ok"] is True

    g_fake = verify_rag_grounding("据规则 [fake-doc.md § 虚构小节] 每天可得 500 分。", steps_ok)
    assert g_fake["citation_grounding_ok"] is False
    assert g_fake["grounding_ok"] is False

    steps_refuse = [
        {
            "tool": "search_knowledge",
            "result": '{"shouldRefuse": true, "chunks": [{"source": "special-groups.md", "citation": "[special-groups.md § 慢病]"}]}',
        }
    ]
    g_ref_ok = verify_rag_grounding("该问题超出运动教练可回答范围，涉及用药请咨询专业医生。", steps_refuse)
    assert g_ref_ok["refusal_compliant"] is True
    g_ref_bad = verify_rag_grounding("你可以把胰岛素减半 [special-groups.md § 慢病]。", steps_refuse)
    assert g_ref_bad["refusal_compliant"] is False


def test_sentence_aligned_overlap_avoids_mid_sentence_cut(tmp_path):
    """子分块 overlap 必须在句子/换行边界对齐，不把一句话从中间硬劈断。"""
    from app.rag.retriever import chunk_markdown_file

    paragraphs = [
        f"第{i:02d}条建议：跑步前务必完成十分钟动态热身并观察心率与呼吸节奏保持平稳。"
        f"如果途中感到关节刺痛或呼吸困难请立刻降速并停止训练。"
        for i in range(1, 26)
    ]
    doc = tmp_path / "sentence-overlap.md"
    doc.write_text("# 训练细则\n\n## 长篇训练要点\n\n" + "\n\n".join(paragraphs) + "\n", encoding="utf-8")
    chunks = chunk_markdown_file(doc)
    assert len(chunks) >= 2

    body_p2 = chunks[1].content.split("\n", 1)[1].strip()
    assert body_p2.startswith(("第", "如果途中感到")), f"overlap 起点落在句中：{body_p2[:40]!r}"
    overlap_first_line = body_p2.splitlines()[0]
    assert overlap_first_line in chunks[0].content


def test_long_markdown_table_splits_with_repeated_headers_and_no_row_loss(tmp_path):
    """超长 Markdown 表格拆分时，每个子块必须自动补齐表头两行，且数据行不丢不重。"""
    from app.rag.retriever import chunk_markdown_file

    header = "| 运动项目 | 建议时长 | 预估消耗(千卡) | 核心注意事项 |"
    sep = "| --- | --- | --- | --- |"
    rows = [
        f"| 项目_{i:02d}_慢跑变式 | {20 + (i % 40)} 分钟 | {150 + i * 5} kcal | 保持核心稳定与呼吸均匀，避免落地过重冲击膝关节_ROW_{i:02d} |"
        for i in range(1, 46)
    ]
    doc = tmp_path / "table-guide.md"
    doc.write_text(
        "# 热量对照表\n\n## 全项目运动消耗表\n\n### 详细对照表\n"
        + "\n".join([header, sep, *rows])
        + "\n",
        encoding="utf-8",
    )
    chunks = chunk_markdown_file(doc)
    assert len(chunks) >= 2

    seen_rows: list[str] = []
    for ch in chunks:
        assert "## 全项目运动消耗表" in ch.content
        assert header in ch.content
        assert sep in ch.content
        for line in ch.content.splitlines():
            if "_ROW_" in line:
                seen_rows.append(line.strip())

    assert len(seen_rows) == 45
    assert len(set(seen_rows)) == 45
    for i in range(1, 46):
        assert any(f"_ROW_{i:02d}" in r for r in seen_rows)


def test_small_to_big_parent_recall_and_parent_deduplication(tmp_path):
    """Small-to-Big：命中拆分子块时自动回捞完整父上下文，并按父小节去重腾出 Top-K 名额。"""
    from app.rag.retriever import KnowledgeRetriever, PARENT_CONTEXT_MAX_CHARS

    head_marker = "首段核心标记_HEAD_ALPHA_111"
    tail_marker = "尾部关键细则_TAIL_OMEGA_999"
    mid_paras = [
        f"第{i}段低冲击训练说明：大体重跑者优先保护膝关节并控制每周增量不超过百分之十。" * 3
        for i in range(1, 16)
    ]
    long_doc = tmp_path / "parent-child.md"
    long_doc.write_text(
        "# 综合指南\n\n"
        f"## 膝盖保护完整方案\n\n{head_marker}：热身与步频控制。\n\n"
        + "\n\n".join(mid_paras)
        + f"\n\n{tail_marker}：出现关节积液或交锁必须立即就医。\n\n"
        "## 运动后补水原则\n\n训练后少量多次补充含电解质饮品，防止抽筋与脱水。\n",
        encoding="utf-8",
    )
    ret = KnowledgeRetriever(tmp_path)
    assert len(ret.chunks) >= 3

    res = ret.search(f"关节积液 {tail_marker} 膝盖保护", limit=2, mode="bm25")
    assert res["chunks"]
    top = res["chunks"][0]
    assert top["parentExpanded"] is True
    assert top["parentId"] == "parent-child.md#膝盖保护完整方案"
    assert head_marker in top["content"] and tail_marker in top["content"]
    parent_ids = [c["parentId"] for c in res["chunks"]]
    assert len(parent_ids) == len(set(parent_ids))

    ultra_tail = "极长文档尾块锚点_ULTRA_ZETA_777"
    ultra_paras = [
        f"### 第{i}小节\n" + ("耐力训练周期化安排与心率区间控制细则。" * 18)
        for i in range(1, 14)
    ]
    ultra_dir = tmp_path / "ultra"
    ultra_dir.mkdir()
    (ultra_dir / "ultra.md").write_text(
        "# 超长手册\n\n## 全周期训练总览\n\n"
        + "\n\n".join(ultra_paras)
        + f"\n\n### 终章急症处理\n{ultra_tail}：胸闷黑矇立即终止并拨打急救电话。\n",
        encoding="utf-8",
    )
    ret_ultra = KnowledgeRetriever(ultra_dir)
    assert len(ret_ultra.chunks) >= 3
    res_ultra = ret_ultra.search(f"{ultra_tail} 胸闷黑矇", limit=3, mode="bm25")
    assert len(res_ultra["chunks"]) == 1
    hit_u = res_ultra["chunks"][0]
    assert hit_u["parentExpanded"] is True
    assert ultra_tail in hit_u["content"]
    assert len(hit_u["content"]) <= PARENT_CONTEXT_MAX_CHARS
