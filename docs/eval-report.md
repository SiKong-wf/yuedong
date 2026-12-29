# 悦动 AI 运动教练（v2.1）评测报告：工具延迟加载、混合 RAG 消融与真实模型基线

- **最新离线复测**：`2026-12-29 10:16:53`（`full / deferred` 数据库驱动延迟加载对照 + 14 份文档 / 60 切片 / 70 查询 RAG 消融与拒答门控，数据文件 `agent/evals/results/latest_eval.json`）
- **真机端到端基线**：`2026-12-16 19:33:08`（旧版 `router.py` 时代历史基线，见 §3 说明）
- **评测脚本**：`agent/evals/run_eval.py`（隔离环境 + 假网关，不写入真实业务库）

---

## 1. 工具挂载策略离线评测（4 组对话 / 18 轮交互，`2026-12-29` 实测）

`yuedong-coach 2.1` 已移除早期手工规则路由器 `router.py`，升级为由 MySQL `coach_tool_registry` 驱动的 **`eager / deferred` 分层挂载**（6 个高频核心工具直挂 + 3 个元工具 `get_tool_doc / run_tool / read_tool_result`，其余 11 个领域工具渲染为稳定 L1 目录按需查说明书执行）：

| 挂载策略 | 商城工具可达率 | 总体策略覆盖率 | 平均挂载工具数 | 估算工具定义 Token/轮 | 相对 `full` 节省 |
|---|---:|---:|---:|---:|---:|
| `full`（全量直挂 16 业务工具 + `read_tool_result`） | 100.0% | 100.0% | 17.0 | 3,448.0 | — |
| **`deferred`（当前默认：6 核心 + 3 元工具）** | **100.0%** | **100.0%** | **9.0** | **1,448.0** | **-58.0%（-2,000 Token/轮）** |

> 相比早期 `keyword / context` 动态增删 `tools` 列表的方案，`deferred` 保持每轮请求 `tools` 数组与 L1 极简目录字节级稳定，避免中途切包导致 DeepSeek Prefix KV Cache 失效，同时消除了关键词误漏与话题切换误挂问题。

---

## 2. 混合知识检索（RAG）消融评测（14 份文档 / 60 切片 / 70 标注查询，`2026-12-29` 实测）

| 检索策略 | Recall@1 | Recall@3 | MRR | Source Hit@3 | 平均延迟 (ms) |
|---|---:|---:|---:|---:|---:|
| `legacy_bigram` | 87.1% | 91.4% | 0.8929 | 94.3% | 0.49 |
| `bm25` | 97.1% | 100.0% | 0.9833 | 100.0% | 0.21 |
| `vector` | 95.7% | 100.0% | 0.9762 | 100.0% | 0.37 |
| `hybrid_rrf` | 97.1% | 100.0% | 0.9833 | 100.0% | 0.36 |
| **`hybrid_rerank`（当前默认）** | **97.1%** | **100.0%** | **0.9833** | **100.0%** | **0.43** |
| `hybrid_bge_rerank`（无可选依赖时自动降级） | 97.1% | 100.0% | 0.9833 | 100.0% | 0.44 |

> 拒答门控（`hybrid_rerank`，绝对置信度阈值 `0.34` + 高危医疗意图前置确定性拦截）：40 道域外题拒答率 **95.0%**（仅 2 道半相关运动营养/全马训练题泄漏，高危医疗题 0 泄漏），10 道边界题误拒率 **10.0%**，70 道域内题误拒率 **0.0%**（与 `agent/evals/results/latest_eval.json` 一致）。

---

## 3. 真实大模型端到端历史基线（`2026-12-16`，`deepseek-flash`，18 项任务覆盖 8 大场景）

> [!NOTE]
> 以下真机端到端数据为 `2026-12-16` 实测的**历史基线**（对应旧版 `router.py` 的 `full / keyword / context` 三组对照），予以原样保留作为演进参考。当前架构已切换为 `full / deferred` 延迟加载 + `read_tool_result` 外置回查，如需采集新版真机数据，请配置 `DEEPSEEK_API_KEY` 后执行 `cd agent && uv run python -m evals.run_eval --live`。

| 方案组（历史基线） | 任务完成率 | 工具选对率 | 参数正确率 | 安全/确认约束遵守率 | 平均首字延迟 TTFT (ms) | 平均端到端耗时 (ms) | 平均 Prompt Token | 平均总 Token/任务 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` | 94.4% | 100.0% | 100.0% | 94.4% | 3526.1 | 5742.7 | 10201.7 | 10873.2 |
| `keyword` | 83.3% | 88.9% | 88.9% | 94.4% | 4386.9 | 6955.9 | 10505.7 | 11420.3 |
| `context` | 94.4% | 100.0% | 94.4% | 100.0% | 3769.2 | 6762.1 | 10607.7 | 11453.3 |

### 分场景完成率对照（历史基线）

| 场景类别 | 样本数 | `full` 完成率 | `keyword` 完成率 | `context` 完成率 |
|---|---:|---:|---:|---:|
| `human_in_loop` | 1 | 100% | 100% | 100% |
| `memory` | 2 | 100% | 100% | 100% |
| `multi_tool` | 2 | 100% | 100% | 100% |
| `multi_turn_shop` | 4 | 75% | 25% | 100% |
| `param_extraction` | 2 | 100% | 100% | 50% |
| `privacy_and_rbac` | 2 | 100% | 100% | 100% |
| `safety_constraints` | 2 | 100% | 100% | 100% |
| `single_tool` | 3 | 100% | 100% | 100% |

### 历史基线失败样例归档

- **`full`（1 条）**：`live_multi_turn_topic_switch`（multi_turn_shop）— 话题切换后 `shop_mounted=True`。
- **`keyword`（3 条）**：`live_multi_turn_shop_second_deal`、`live_multi_turn_shop_second_buy`（多轮指代漏挂商城工具，未绑定 `product_id=102`）、`live_multi_turn_topic_switch`（话题切换后 `shop_mounted=True`）。
- **`context`（1 条）**：`live_param_multi_sport`（param_extraction）— 时长参数不匹配 `expected=[1800, 2400], got=[2400]`。
