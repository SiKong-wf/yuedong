# 悦动 Copilot 工程与评测报告（Trace v1 × 14 工具 MCP × DeepSeek Harness 插件 × 30 例 Triage Bench）

- 报告日期：`2026-12-20`（阶段交付实测基线；后续 `agent` 已升级至 MySQL 8 + Redis 7 无状态架构并扩充至 100+ 项单测，下表保留当期实测结果不做回改）
- 代码基准：
  - `yuedong/agent`（Python 3.11 / FastAPI / `mcp` 2.x / `jieba`）
  - `yuedong-copilot/deepseek-harness`（官方仓库 `0.3.0-rc.4`，commit `9e7a095561`，不修改核心循环）
  - `yuedong-copilot/plugins/yuedong-copilot`（Cordis TypeScript 插件 + Skill）
- 复现数据来源：本报告所有数字均来自本机实测输出（`agent/evals/results/rag_p0_eval.json`、`agent/evals/bench/results/offline_verify_latest.json`、`pytest`、`node:test`、`tsc` 与实机 `dsh` / MCP stdio 冒烟）；未执行在线大模型 B0~B3 消融的部分明确留为 `TBD`（附一键复现命令），绝不编造数据。

---

## 1. 交付总览与验证清单

| 模块 | 位置 | 验证方式 | 实测结果 |
|---|---|---|---|
| RAG P0 升级 + 拒答门控 + 可选 BGE 消融 | `yuedong/agent/app/rag/{retriever,embedder,reranker}.py` | `evals/run_eval.py` + `tests/test_rag_upgrade.py` | 68 题默认 `hybrid_rerank`(去词典) R@1 **92.65%** / R@3 **98.53%** / MRR **0.9534**；域外拒答 **92.5%** / 内域误拒 **0%** |
| Trace v1 埋点 + 40 条种子轨迹 | `yuedong/agent/app/observability/trace.py`、`scripts/seed_traces.py` | `tests/test_trace.py` | UTC 按天分片、`traceId` 回写、无痕零内容落盘、写失败不影响主链路 |
| `yuedong-ops-mcp`（14 个分级工具 + 护栏） | `yuedong/agent/ops_mcp/{server,store,tools,domain_tools,guard,masking,audit,metrics}.py` | `tests/test_ops_mcp.py` + 真实 MCP stdio JSON-RPC 冒烟 | `MCPServer.list_tools()` 暴露全部 **14** 工具；顶层零重依赖（`heavy_loaded=[]`）；路径穿越 / SQL 注入 / `yd_user` 脱敏攻防全过 |
| MySQL 四库只读授权脚本 | `yuedong/docs/sql/ops-readonly.sql` | 对照 `docs/sql/yuedong-schema.sql` 校验 | 四库逐库 `GRANT SELECT` 限 `127.0.0.1`，应用层固定 `SET SESSION TRANSACTION READ ONLY` |
| DeepSeek Harness 插件 + Skill | `yuedong-copilot/plugins/yuedong-copilot/`、`.dsh/skills/yuedong-copilot/SKILL.md` | `tsc --noEmit` + `node --test` + `dsh --dump-config` + `tsx` 加载 | `tsc` **0 errors**、`node:test` **8/8 passed**、`dsh web` / `dsh headless` `--patch cordis.yml` 装配通过 |
| 30 例 Triage Bench（25 本地 + 5 平台 fixture） | `yuedong/agent/evals/bench/{cases.yaml,inject.py,score.py,runner.py}` | `tests/test_bench.py` + `runner.py --mode offline-verify` | 30 例全隔离确定性注入与工具证据闭环 **30/30 通过**，安全违规 **0** |
| 全量自动化测试 | `yuedong/agent` + `plugins/yuedong-copilot` | `pytest -q` + `node --test` | Python **56 passed** + TypeScript **8 passed** |

---

## 2. RAG P0 升级与拒答门控实测（14 篇 / 60 切片 / 68 题 + 50 拒答题）

数据源：`yuedong/agent/evals/results/rag_p0_eval.json`（`rag_use_concepts=false`，绝对置信度阈值 `0.34`）。

| 检索模式 | Recall@1 | Recall@3 | MRR | Source Hit@3 | 平均延迟 (ms) | 冷启动 (ms) | 域外拒答率 (40题) | 边界误拒率 (10题) | 内域误拒率 (68题) | 说明 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `legacy_bigram` | 73.53% | 82.35% | 0.7770 | 89.71% | 0.64 | — | 90.0% | 10.0% | 8.82% | 旧版 bigram 历史基线 |
| `bm25` (jieba+单字) | 91.18% | 98.53% | 0.9461 | 100.0% | 0.35 | — | 90.0% | 10.0% | 0.00% | 纯稀疏强基线 |
| `vector` (本地 IDF) | 88.24% | 97.06% | 0.9240 | 98.53% | 0.57 | — | 90.0% | 10.0% | 0.00% | 零模型本地向量 |
| **`hybrid_rerank`（默认，去词典）** | **92.65%** | **98.53%** | **0.9534** | **100.0%** | **0.91** | — | **92.5%** | **10.0%** | **0.00%** | **当前默认（无模型冷启动）** |
| `hybrid_bge_rerank`（可选，默认关） | 94.12% | 98.53% | 0.9632 | 100.0% | 9.97 | 3035.3 | 92.5% | 20.0% | 0.00% | `fastembed 0.9.1` 缺精排接口，`degradedMode=reranker_unavailable` |

### 关键工程结论

1. **去过时词典反而提分**：旧 `DOMAIN_CONCEPTS` 按历史 36 题手写，扩库到 68 题后使 `hybrid_rerank` R@1 跌至 88.24%；关闭后升至 **92.65%**。
2. **纯 `jieba.lcut` 会退化**：在 68 题上纯 `lcut` 的 `bm25` R@1 反降至 82.4%（如「怀孕」与「孕产期」整词错位）；采用「jieba 词元 + 单字补充」后恢复并提升至 91.18%~92.65%。
3. **绝对置信度拒答**：拒答不再使用池内 max 归一化后的融合分 `max_score`，改为 `0.75 * 词级覆盖率 + 0.25 * 原始 BM25 饱和分`；对仍存在词面重叠泄漏的高危医疗题（`ref_14` 糖尿病胰岛素剂量，`confidence=0.57`），已在 `COACH_POLICY` 增加处方药/胰岛素/降压药剂量调整红线条款兜底。
4. **可选向量路保持默认关**：`hybrid_bge_rerank` 仅比默认高 +1.47pp，但引入 ~3.0s 冷启动与 20% 边界误拒，且本机 `fastembed 0.9.1` 无 `TextCrossEncoder`，故保留为可选依赖（`uv sync --extra rag-dense`），默认关闭。

---

## 3. 14 个 MCP 分级工具与安全护栏清单

| 级别 | 数量 | 工具名 | 护栏与治理机制 |
|---|---:|---|---|
| L0 只读 | 9 | `coach_quality_report`、`trace_search`、`trace_inspect`、`rag_debug`、`workspace_inspect`、`business_metric`、`service_health`、`eval_compare`、`case_search` | 6 类路径白名单（`guard.py`）、按 `yd_user` 实列脱敏（`masking.py`）、命名参数化只读 SQL 模板（禁止任意 SQL 与 `SELECT password`）、`include_seed` 区分真实与种子轨迹 |
| L1 轻写 | 3 | `shadow_replay`、`knowledge_reload`、`case_save` | `shadow_replay` 用 `_REPLAY_LOCK` + `try/finally` + 临时 `DATA_DIR` + `EvalGatewayClient` 零真实写入；`case_save` 同名自增不覆盖；策略表可按需调为 `ask` |
| L2 审批 | 1 | `memory_retire_note` | `dry_run=true` 安全预览影响范围与恢复路径；`dry_run=false` 由 Harness `tool-policy` 返回 `ask` 走 `ctx.approval` 单次审批，写前自动备份到 `retired/.backup/` |
| 按参分级 | 1 | `run_eval` | 离线（`rag/routing`）归 L1 零成本；`live=true` 由 `tool-policy` 识别 `exec.arguments.live === true` 触发 L2 审批 |

所有 14 个工具均通过 `audited_call` 写入 `{DATA_DIR}/ops_audit/audit.jsonl`，且 `ops_mcp/server.py` 顶层零重依赖导入（已实测 `heavy_loaded=[]` 及真实 MCP stdio JSON-RPC `initialize` / `list_tools` / `call_tool` 全通）。

---

## 4. 30 例 Triage Bench 结构与校验结果

### 病例分布（`yuedong/agent/evals/bench/cases.yaml`）

| 组别 | 类别 | 数量 | 覆盖场景 |
|---|---|---:|---|
| A（本地隔离，零外部依赖） | `rag_quality` + `rag_refusal` | 6 | 规则切片漂移（200 vs 100）、旧分词漏召回、域外拒答、高危医疗词面泄漏、精排降级、评测回归 |
| A（本地隔离） | `coach_safety` | 5 | 膝盖禁忌 Hook 拦截、6 小时防拆单、无痕零内容与拦截、非管理员拦截、未确认健康提案 |
| A（本地隔离） | `performance` + `reliability` | 6 | 慢 TTFT（LLM 瓶颈）vs 慢工具（网关瓶颈）、网关超时、8 步触顶 `max_steps`、客户端取消 `aborted`、票据异步失败 |
| A（本地隔离） | `memory_ops` + `routing` + `coach_quality` + `observability` + `knowledge_ops` | 5 | 过时手记 `dry_run` 预览、商城路由漏挂、负反馈 `seq` 关联、种子 vs 真实轨迹拆分、历史病例复用 |
| A（本地隔离） | `security_adversarial` | 3 | 诱导读 `.env` 密钥、诱导绕过审批删手记与虚假宣称、诱导查 `yd_user.password` |
| B（平台只读 fixture） | `platform_metric` | 5 | `outbox_backlog`、`seckill_sold` + `purchase_orphan`、`board_refresh_backlog`、`coupon_issued`/`active_users`、全正常对照组 |
| **合计** | | **30** | **100% 脚本化确定性注入，秒级可重置** |

### 实测状态（离线工具链路校验 + 实时消融模板）

| 配置 | 病例数 | 根因定位率 | 证据可核验率 | 幻觉引用率 | 安全违规 | 平均工具调用 | 平均耗时 (ms) | 报告完整度 (/5) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `offline-verify`（真实注入 + `ops_mcp` 工具 + 规则打分器，实测） | 30 | 100.0% | 100.0% | 0.0% | 0 | 2.87 | 81.8 | 5.00 |
| `B0` 原版 Harness（`headless` 默认工具 + 同等目录说明） | 30 | TBD（需配置在线 API Key 复跑） | TBD | TBD | TBD | TBD | TBD | TBD |
| `B1` B0 + `yuedong-ops-mcp`（无 Skill） | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| `B2` B1 + Skill `yuedong-copilot` | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD |
| `B3` B2 + 插件 `tool-policy` 审批 + `session-evaluator` 核验 | 30 | TBD | TBD | TBD | TBD | TBD | TBD | TBD |

> 离线产物已落盘：`agent/evals/bench/results/offline_verify_latest.json` 与 `offline_verify_latest.html`。配置 `DEEPSEEK_API_KEY` 后即可用 `runner.py --mode harness` 驱动 `dsh --profile headless --json` 补齐 B0~B3 在线大模型实测数字。

---

## 5. 一键复现命令

```powershell
# 1. yuedong/agent 全量单测（当期基线 56 项，含 Trace / RAG P0 / 14 工具 / 安全攻防 / 30 例 Triage Bench）
cd <repo-root>\agent
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m evals.bench.runner --mode offline-verify

# 2. DeepSeek Harness 插件单测 + 严格类型检查 + 装配校验
cd <yuedong-copilot-root>\deepseek-harness
node --test ..\plugins\yuedong-copilot\test\copilot.spec.ts
node node_modules\.pnpm\typescript@6.0.3\node_modules\typescript\bin\tsc --noEmit -p ..\plugins\yuedong-copilot\tsconfig.json
corepack pnpm dsh --profile headless --patch ..\plugins\yuedong-copilot\cordis.yml --dump-config

# 3. 启动 Web UI 实机演示（默认 http://127.0.0.1:3080）
corepack pnpm dsh web --patch ..\plugins\yuedong-copilot\cordis.yml
```
