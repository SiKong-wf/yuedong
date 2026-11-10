# 多 Agent 评测报告（2026-11-10）

- 模型：`deepseek-flash`
- 环境：本地多 Agent 栈（Coordinator 8090、Memory 8092、Data 8093、Safety 8094、Training 8095、General 8096、MCP 8091、Java Gateway 8080）
- 真实 LLM：路由兜底与延迟/成本基准会调用 DeepSeek；记忆评测不调用 LLM
- 脚本：`agent/eval/routing_eval.py`、`agent/eval/memory_eval.py`、`agent/eval/benchmark_eval.py`
- 明细：`agent/eval/routing_result.json`、`memory_result.json`、`benchmark_result.json`

## 1. 路由准确率（30 条标注问题）

| 类别 | 修复前 | 修复后 |
|---|---:|---:|
| data | 8/8 | 8/8 |
| safety | 5/7 | 7/7 |
| training | 7/7 | 7/7 |
| general | 8/8 | 8/8 |
| **总计** | **28/30 = 93.3%** | **30/30 = 100%** |

修复前的两条错误都来自关键词优先级：

- “心脏病能高强度训练吗” → training（命中“训练”）
- “这个动作安全吗” → training（命中“动作”）

已调整规则：数据关键词优先；出现“疼/伤/风险/禁忌/安全/心脏”且没有“计划/安排/怎么练/组数/次数”等明确计划词时，先走 safety；“我膝盖有伤，这周怎么练”仍走 training，因为需要计划并携带 Safety 约束。

注意：30 条是当前开发集，不是独立留出集；100% 不能外推为线上准确率，后续需要扩充标注集并做 held-out 评测。

## 2. 长期记忆 30 条评测

| 子项 | 结果 |
|---|---:|
| canonical / alias 解析 | 10/10 |
| 记忆召回（top 5） | 10/10 |
| forget 候选与安全 | 9/10 |
| **总计** | **29/30 = 96.7%** |

失败项：用户说“忘记我的工作”，系统没有召回 `profile.occupation`（value 为“软件工程师”）。这是语义映射不足，不是误删；`auto_delete_memory_id` 为空，系统不会静默删除。后续可增加“工作/职业/岗位”等别名或提高 trgm/vector 候选阈值策略。

## 3. 多 Agent vs 单 Agent 延迟/成本（8 题）

同一批问题各跑一次，另做一次预热不计入样本。单 Agent 直接调用 `run_agent`（本地 MCP + Java Gateway）；多 Agent 经 Coordinator SSE。

| 指标 | 单 Agent | 多 Agent | 变化 |
|---|---:|---:|---:|
| 延迟中位数 | 5.76s | 4.15s | -28% |
| 延迟 P95 | 14.39s | 22.61s | +57% |
| 总 token | 31,045 | 9,574 | -69% |
| 输入 token | 26,030 | 6,870 | -74% |
| 输出 token | 5,015 | 2,704 | -46% |

结论：

- **成本/上下文规模**：多 Agent 明显更省 token（约 -69%），主要因为专家 prompt 更短、按需调用，不把全部工具/历史塞进一个长上下文。
- **延迟**：中位数更好，但尾部更差。training 题（Data+Safety+Training）和触发 Safety 的 general 题会串行/多跳，P95 达 22.6s；单 Agent 在普通题上 P95 更低。
- **路由**：8 题全部落到预期链路：general 6、safety 2、data 2、training 1（q1 general 触发 Safety 补调；q8 training 走 Data+Safety+Training）。

## 4. 评测中发现并修复的问题

1. **Safety/Training JSON 被截断**：`deepseek-flash` 会消耗 reasoning tokens，原 `max_tokens` 700/1600 不够，导致 Safety 保守拒答、Training 空计划。已提高到 4000/6000（General 2000→4000）。
2. **无 token 计量**：在 `chat_json` 与流式 Agent 中增加 usage 采集，`done` 事件汇总 `usage`，本次基准使用真实 token 数。
3. **Compose 模型缓存**：Memory 容器使用空命名卷时首次下载 embedding 模型可能超时，导致聊天 503；已改为绑定宿主 `agent/data/models` 缓存。
4. **路由优先级**：safety 与 training 关键词冲突，修复后 30/30。

## 5. 限制

- 路由 30 条、记忆 30 条、延迟 8 题，样本小；延迟每配置只跑一次，未做多轮均值和置信区间。
- 没有做 LLM-as-judge 或人工答案质量评分；本报告只量化路由、记忆候选、延迟和 token。
- 货币成本未读取账单；只报告 token。若按你的 DeepSeek 单价计费，成本 = 输入 token × 输入单价 + 输出 token × 输出单价。
- 单 Agent 使用本地 MCP/Java；多 Agent 使用本地服务栈，未在 Compose 内重复跑全部基准。
- 记忆评测是确定性 canonical/召回/forget 测试，不覆盖 LLM 抽取质量。
