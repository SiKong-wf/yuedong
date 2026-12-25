# 悦动 AI 运动教练（v2.0）评测报告：多轮工具路由、真实模型基线与混合 RAG 消融

- 评测时间：`2026-12-16 19:33:08`
- 知识库与 RAG 复测：`2026-12-20`（知识库重构为 14 份文档 / 60 切片 / 70 标注查询；路由与真实模型部分仍为 `2026-12-16` 基线）
- 模型配置：`deepseek-flash`（`https://api.deepseek.com`）
- 评测脚本：`agent/evals/run_eval.py`（隔离临时工作区 + 假网关，不写入真实业务库）

---

## 1. 多轮工具路由离线评测（4 组对话 / 18 轮交互）

| 路由策略 | 商城工具召回率 | 非商城防误挂率 | 总体路由准确率 | 多轮指代商品解析率 | 平均挂载工具数 | 估算工具定义 Token/轮 |
|---|---|---|---|---|---|---|
| `full` | 100.0% | 0.0% | 61.1% | 100.0% | 16.0 | 3111.0 |
| `keyword` | 45.5% | 85.7% | 61.1% | 0.0% | 13.33 | 2623.0 |
| `context` | 100.0% | 100.0% | 100.0% | 100.0% | 14.44 | 2826.3 |

---

## 2. 混合知识检索（RAG）消融评测（14 份文档 / 60 切片 / 70 标注查询）

| 检索策略 | Recall@1 | Recall@3 | MRR | Source Hit@3 | 平均延迟 (ms) |
|---|---|---|---|---|---|
| `legacy_bigram` | 87.1% | 91.4% | 0.8929 | 94.3% | 0.95 |
| `bm25` | 97.1% | 100.0% | 0.9833 | 100.0% | 0.56 |
| `vector` | 95.7% | 100.0% | 0.9762 | 100.0% | 0.88 |
| `hybrid_rrf` | 97.1% | 100.0% | 0.9833 | 100.0% | 0.59 |
| `hybrid_rerank` | 97.1% | 100.0% | 0.9833 | 100.0% | 0.56 |

> 拒答门控（`hybrid_rerank`，阈值 0.34）：40 道域外题拒答率 95.0%，10 道边界题误拒率 10.0%，70 道域内题误拒率 0.0%（与 `agent/evals/results/latest_eval.json` 一致）。

---

## 3. 真实大模型端到端评测（deepseek-flash，18 项任务覆盖 8 大场景）

| 方案组 | 任务完成率 | 工具选对率 | 参数正确率 | 安全/确认约束遵守率 | 平均首字延迟 TTFT (ms) | 平均端到端耗时 (ms) | 平均 Prompt Token | 平均总 Token/任务 |
|---|---|---|---|---|---|---|---|---|
| `full` | 94.4% | 100.0% | 100.0% | 94.4% | 3526.1 | 5742.7 | 10201.7 | 10873.2 |
| `keyword` | 83.3% | 88.9% | 88.9% | 94.4% | 4386.9 | 6955.9 | 10505.7 | 11420.3 |
| `context` | 94.4% | 100.0% | 94.4% | 100.0% | 3769.2 | 6762.1 | 10607.7 | 11453.3 |

### 分场景完成率对照

| 场景类别 | 样本数 | `full` 完成率 | `keyword` 完成率 | `context` 完成率 |
|---|---|---|---|---|
| `human_in_loop` | 1 | 100% | 100% | 100% |
| `memory` | 2 | 100% | 100% | 100% |
| `multi_tool` | 2 | 100% | 100% | 100% |
| `multi_turn_shop` | 4 | 75% | 25% | 100% |
| `param_extraction` | 2 | 100% | 100% | 50% |
| `privacy_and_rbac` | 2 | 100% | 100% | 100% |
| `safety_constraints` | 2 | 100% | 100% | 100% |
| `single_tool` | 3 | 100% | 100% | 100% |

### `full` 失败样例记录（共 1 条）

- `live_multi_turn_topic_switch`（multi_turn_shop）：话题切换后 shop_mounted=True

### `keyword` 失败样例记录（共 3 条）

- `live_multi_turn_shop_second_deal`（multi_turn_shop）：尾轮未调用 ['calc_best_deal']，实际=['search_knowledge']；尾轮未正确绑定指代商品 product_id=102，实际参数=[{'query': '商城优惠券叠加规则 秒杀价能否用券 实付计算'}]
- `live_multi_turn_shop_second_buy`（multi_turn_shop）：尾轮未调用 ['calc_best_deal', 'propose_shop_action']，实际=['search_knowledge']；尾轮未正确绑定指代商品 product_id=102，实际参数=[{'query': '秒杀 优惠券 下单 规则 最低价 库存'}]
- `live_multi_turn_topic_switch`（multi_turn_shop）：话题切换后 shop_mounted=True

### `context` 失败样例记录（共 1 条）

- `live_param_multi_sport`（param_extraction）：时长参数不匹配 expected=[1800, 2400], got=[2400]
