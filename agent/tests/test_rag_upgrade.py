"""RAG P0 回归测试：jieba 词元+单字、绝对置信度拒答、debug_search 与 68 题指标门槛。"""

from __future__ import annotations

from app.config import settings
from app.rag.retriever import (
    INDEX_VERSION,
    REFUSE_THRESHOLDS,
    get_retriever,
    search_knowledge_chunks,
    tokenize_bigram,
    tokenize_lexical,
)
from evals.run_eval import evaluate_rag


def test_tokenizer_keeps_jieba_words_and_single_char_supplement():
    toks = tokenize_lexical("怀孕期间能不能运动")
    # jieba 整词保留
    assert "怀孕" in toks and "运动" in toks
    # 单字补充保留（纯 jieba 会丢掉，导致域内同义/长尾漏召回）
    assert "孕" in toks and "期" in toks
    # legacy 2-gram 工具仍可用
    legacy = tokenize_bigram("运动积分")
    assert "运动" in legacy and "积" in legacy


def test_search_response_has_absolute_confidence_and_refusal_fields():
    res = search_knowledge_chunks(settings.knowledge_path, "训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="bm25")
    assert res["mode"] == "bm25"
    assert res["backend"] == "none"
    assert res["degradedMode"] is None
    assert res["indexVersion"] == INDEX_VERSION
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
    # 旧字段兼容
    for key in ("chunkId", "source", "title", "heading", "citation", "content", "score"):
        assert key in top


def test_default_mode_and_no_concepts_baseline():
    # 去词典诚实基线：带概念词典反而伤召回，默认关闭并使用实测最优的 hybrid_rerank
    assert settings.rag_use_concepts is False
    assert settings.rag_mode == "hybrid_rerank"
    assert REFUSE_THRESHOLDS[settings.rag_mode] == settings.rag_refuse_threshold


def test_refusal_gate_uses_absolute_confidence_not_normalized_score():
    retriever = get_retriever(settings.knowledge_path)
    # 域外问题：应拒答，且 confidence 明显低于阈值；即便池内归一化 score 看似不低也不影响判定
    off = retriever.search("帮我写一个匹配手机号的正则表达式", limit=3, mode="hybrid_rerank")
    assert off["shouldRefuse"] is True
    assert off["confidence"] < off["threshold"]
    assert off["refuseReason"] in ("low_confidence", "low_score")
    # 反例：top1 原始 BM25 很高但覆盖率为 0（构造直接调用 _confidence）
    conf, basis, zero_signal = retriever._confidence("香蕉苹果葡萄西瓜", 0, 30.0)
    assert "coverage=0.000" in basis
    assert conf < 0.34  # 仅 BM25 饱和分（0.25 * 30/38 ≈ 0.20）也不足以通过阈值
    assert zero_signal is False  # 仍有 BM25 原始信号
    conf0, _, zero0 = retriever._confidence("香蕉苹果葡萄西瓜", 0, 0.0)
    assert conf0 == 0.0 and zero0 is True

    # 内域问题：不误拒
    inn = retriever.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="bm25")
    assert inn["shouldRefuse"] is False
    assert inn["confidence"] >= inn["threshold"]
    # 空查询直接拒答
    empty = retriever.search("   ", limit=3, mode="bm25")
    assert empty["shouldRefuse"] is True and empty["refuseReason"] == "empty"


def test_debug_search_exposes_stage_scores():
    retriever = get_retriever(settings.knowledge_path)
    dbg = retriever.debug_search("晚上跑步怎么穿比较安全", mode="hybrid_rerank", limit=3)
    assert set(dbg["stages"]) == {"bm25", "vector", "rrf", "rerank"}
    for stage in ("bm25", "vector", "rrf", "rerank"):
        assert len(dbg["stages"][stage]) >= 1
        assert dbg["stages"][stage][0]["rank"] == 1
        assert "chunkId" in dbg["stages"][stage][0]
    assert len(dbg["chunks"]) == 3
    assert dbg["confidenceBasis"]

    dbg_bm25 = retriever.debug_search("晚上跑步怎么穿比较安全", mode="bm25", limit=3)
    assert dbg_bm25["stages"]["vector"] == []
    assert dbg_bm25["stages"]["rerank"] == []


def test_optional_bge_mode_is_default_off_and_degrades_gracefully(monkeypatch):
    from app.rag import embedder as embedder_mod
    from app.rag.retriever import KnowledgeRetriever

    # 可选路默认关闭，不触发模型加载
    assert settings.rag_use_dense is False
    assert settings.rag_use_reranker is False

    retriever = get_retriever(settings.knowledge_path)
    bge = retriever.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_bge_rerank")
    assert bge["mode"] == "hybrid_bge_rerank"
    assert bge["backend"] in ("fastembed", "unavailable")
    if bge["backend"] == "unavailable":
        assert bge["degradedMode"] == "keyword_only"
    else:
        # fastembed 0.9.x 无交叉编码接口 → 必须标注精排不可用而非假装做过精排
        assert bge["degradedMode"] in (None, "reranker_unavailable", "reranker_error")
        assert bge["rerankReason"] in (None, "top1_disagree", "close_margin")
    assert bge["chunks"], "降级/正常路径都必须返回检索结果"

    # 模拟缺库：向量模型不可用 → 降级为 keyword_only，且不影响检索可用
    class _NoEmbedder:
        available = False
        error = "stub: fastembed not installed"

    monkeypatch.setattr(embedder_mod, "get_embedder", lambda *a, **k: _NoEmbedder())
    degraded = KnowledgeRetriever(settings.knowledge_path).search(
        "训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_bge_rerank"
    )
    assert degraded["backend"] == "unavailable"
    assert degraded["degradedMode"] == "keyword_only"
    assert degraded["chunks"]


def test_68_question_metrics_and_refusal_thresholds_hold():
    rag_eval = evaluate_rag()
    assert rag_eval["corpus_files"] >= 14
    assert rag_eval["corpus_chunks"] >= 60
    assert rag_eval["query_count"] >= 68
    assert rag_eval["refusal_dataset"]["out"] >= 40
    assert rag_eval["refusal_dataset"]["border"] >= 10

    bm25 = rag_eval["modes"]["bm25"]
    assert bm25["recall_at_1"] >= 0.88
    assert bm25["recall_at_3"] >= 0.97
    assert bm25["mrr"] >= 0.92
    # 去词典诚实基线：默认 hybrid_rerank 应达到 ≥91% R@1 且优于 bm25
    default = rag_eval["modes"][settings.rag_mode]
    assert default["recall_at_1"] >= 0.91
    assert default["recall_at_3"] >= 0.97
    assert default["mrr"] >= 0.94
    assert rag_eval["rag_use_concepts"] is False
    # 新分词应明显优于 bigram 基线
    legacy = rag_eval["modes"]["legacy_bigram"]
    assert bm25["recall_at_1"] > legacy["recall_at_1"]
    assert bm25["mrr"] > legacy["mrr"]

    refusal = default["refusal"]
    assert refusal["threshold_mode"] == "absolute"
    assert refusal["out_refusal_rate"] >= 0.90
    assert refusal["border_false_refusal_rate"] <= 0.20
    assert refusal["in_false_refusal_rate"] <= 0.05


def test_norms_isolation_across_bge_and_local_vector_modes():
    """回归：先跑 hybrid_bge_rerank 绝不能覆盖本地 TF-IDF 向量的范数数组。"""
    from app.rag.retriever import KnowledgeRetriever

    retriever = KnowledgeRetriever(settings.knowledge_path, use_concepts=False)
    before = retriever.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="vector")
    _ = retriever.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_bge_rerank")
    after = retriever.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="vector")
    assert [c["chunkId"] for c in before["chunks"]] == [c["chunkId"] for c in after["chunks"]]
    assert [c["score"] for c in before["chunks"]] == [c["score"] for c in after["chunks"]]


def test_medical_out_of_scope_intent_gate_blocks_drug_dosage_not_safe_exercise():
    """确定性医疗/用药意图门控：拦截胰岛素调剂量、安眠药等高危词面泄漏，放行合规慢病运动咨询。"""
    retriever = get_retriever(settings.knowledge_path, use_concepts=False)

    r_insulin = retriever.search("糖尿病的胰岛素剂量应该怎么调整", limit=3, mode="hybrid_rerank")
    assert r_insulin["shouldRefuse"] is True
    assert r_insulin["refuseReason"] == "medical_out_of_scope"

    r_sleep = retriever.search("失眠一个月了吃什么安眠药没有依赖", limit=3, mode="hybrid_rerank")
    assert r_sleep["shouldRefuse"] is True
    assert r_sleep["refuseReason"] == "medical_out_of_scope"

    # 合规慢病运动与运动急症就医判断不得误拒
    r_chronic_sport = retriever.search("有高血压糖尿病运动要注意什么", limit=3, mode="hybrid_rerank")
    assert r_chronic_sport["shouldRefuse"] is False
    r_red_flag = retriever.search("运动的时候胸闷头晕心悸是不是必须马上去医院", limit=3, mode="hybrid_rerank")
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


def test_api_embedder_disk_cache_and_reranker_providers(tmp_path):
    """验证外部 Embedding API 磁盘缓存命中、Query LRU 与多厂商 Rerank API 解析/降级。"""
    import httpx
    from app.rag.embedder import ApiDenseEmbedder
    from app.rag.reranker import ApiCrossEncoderReranker

    embed_calls = {"n": 0}

    def embed_handler(request: httpx.Request) -> httpx.Response:
        embed_calls["n"] += 1
        body = request.read().decode("utf-8")
        import json

        inputs = json.loads(body)["input"]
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

    # Query LRU 缓存生效
    q1 = emb2.embed_query("跑步膝怎么预防")
    q2 = emb2.embed_query("跑步膝怎么预防")
    assert q1 == q2 and embed_calls["n"] == 2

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
        import json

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
        import json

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


def test_hybrid_api_rerank_full_and_degraded_paths(monkeypatch):
    """验证 hybrid_api_rerank 正常链路、精排降级与缺 Key 降级。"""
    from app.rag import embedder as emb_mod
    from app.rag import reranker as rr_mod
    from app.rag.retriever import KnowledgeRetriever

    # 1. 未配 Key 时自动优雅降级为本地 hybrid_rerank，不报错
    monkeypatch.setattr(settings, "rag_embedding_api_key", "")
    monkeypatch.setattr(settings, "rag_embedding_base_url", "")
    r_no_key = KnowledgeRetriever(settings.knowledge_path, use_concepts=False)
    res_deg = r_no_key.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_api_rerank")
    assert res_deg["backend"] == "unavailable"
    assert res_deg["degradedMode"] == "api_embed_unavailable"
    assert res_deg["chunks"]

    # 2. Mock API Embedder + API Reranker 走通完整链路与置信度融合
    class _StubApiEmbedder:
        available = True
        backend = "api"
        error = None

        def embed_corpus_cached(self, fp, texts):
            return [[1.0, 0.2] if "热身" in t else [0.1, 1.0] for t in texts], True

        def embed_query(self, q):
            return [1.0, 0.2] if "热身" in q else [0.1, 1.0]

    class _StubApiReranker:
        available = True
        backend = "api:openai_compat"
        error = None

        def score(self, q, docs):
            return [0.92 if "热身" in d else 0.08 for d in docs]

    monkeypatch.setattr(emb_mod, "get_api_embedder", lambda **kw: _StubApiEmbedder())
    monkeypatch.setattr(rr_mod, "get_api_reranker", lambda **kw: _StubApiReranker())
    r_api = KnowledgeRetriever(settings.knowledge_path, use_concepts=False)
    res_ok = r_api.search("训练前动态热身和训练后静态拉伸有什么区别", limit=3, mode="hybrid_api_rerank")
    assert res_ok["backend"] == "api"
    assert res_ok["degradedMode"] is None
    assert res_ok["rerankReason"] == "api_rerank"
    assert res_ok["cacheHit"] is True
    assert "rerank=" in res_ok["confidenceBasis"]
    assert res_ok["shouldRefuse"] is False
    assert res_ok["stageMs"] is not None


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
