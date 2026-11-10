# 悦动 AI 教练多 Agent 实施路线图

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把当前单 Agent 逐步拆成 Coordinator + Memory + Data + Safety + Training + General 六服务，保持现有 `/agent/**` 行为兼容。

**Architecture:** 主链路同步 HTTP，记忆抽取/摘要/审计/评测走 RabbitMQ outbox 异步旁路；Memory Service 独占 `yuedong_agent` 数据库；Compose 先行，服务无状态、配置外置、健康检查齐全，后续可迁 K8s。

**Tech Stack:** Python 3.11、FastAPI、httpx、SQLAlchemy async、PostgreSQL + pgvector、RabbitMQ、Docker Compose、pytest。

---

## 1. 执行原则

1. 严格按 Phase 顺序，不跳阶段。
2. 每个 Phase 结束时系统必须可运行、可回滚。
3. 先 TDD：写失败测试 → 最小实现 → 跑通 → 小提交。
4. Coordinator 不允许直接访问 `yuedong_agent` 数据库；只有 Memory Service 有数据库账号。
5. 每个内部接口都必须带 `X-Internal-Token` 和 `X-Request-Id`。
6. 每完成一个 Phase 更新一次 `.env.example`、README 和 smoke 脚本。

## 2. Phase 总览

| Phase | 目标 | 服务 | 退出条件 | 详细计划 |
|---|---|---|---|---|
| Phase 0 | 抽 Memory Service，Coordinator 变薄 | Coordinator + Memory | 现有单 Agent 行为不变，Coordinator 无直接 DB | [phase0](2026-11-10-multi-agent-phase0-memory-service.md) |
| Phase 1 | Coordinator 路由 + Data + General | + Data + General | 数据问题走 Data，一般问题走 General，Training 不承接 general | [phase1](2026-11-10-multi-agent-phase1-coordinator-data-general.md) |
| Phase 2 | Safety + Training 计划链 | + Safety + Training | 伤病约束生效，Safety 一票否决，计划合规 | [phase2](2026-11-10-multi-agent-phase2-safety-training.md) |
| Phase 3 | 异步 outbox、可观测性 | 全服务 | outbox/重试/DLQ/追踪/指标可用 | [phase3](2026-11-10-multi-agent-phase3-outbox-observability.md) |
| Phase 4 | Compose、CI、K8s 兼容 | 全服务 | 一条命令启动，单服务可独立发布 | [phase4](2026-11-10-multi-agent-phase4-compose.md) |

## 3. 依赖关系

```text
Phase 0 Memory Service
  ↓
Phase 1 Coordinator + Data + General
  ↓
Phase 2 Safety + Training
  ↓
Phase 3 RabbitMQ outbox + 可观测性
  ↓
Phase 4 Compose + CI + K8s 兼容
```

Phase 0 是所有后续工作的前置：如果 Coordinator 还直接读写数据库，后面的专家服务会继续绕过 Memory Service，服务边界无法成立。

## 4. 每个 Phase 的验收方式

| Phase | 必测 |
|---|---|
| 0 | Memory Service 契约测试；Coordinator 无 `SessionLocal`；现有 smoke 通过；会话/记忆接口兼容 |
| 1 | 路由准确率；Data 工具调用；General 回答；needsData/needsSafety 补调最多一轮 |
| 2 | 伤病约束；Safety 否决；Training 计划合规；多专家冲突降级 |
| 3 | outbox 不丢事件；消费幂等；DLQ；请求追踪；指标 |
| 4 | 干净环境 Compose 启动；单服务重启；CI 构建/测试 |

## 5. 关键边界

- 只有 Memory Service 访问 PostgreSQL。
- Data Expert 只访问 MCP 业务工具；不访问知识库。
- Safety/Training/General 通过 Memory Service 访问记忆和知识库。
- 用户 JWT 只传 Data Expert，用于 MCP → Java Gateway。
- Coordinator 不直接访问 MCP 或数据库。
- Training Expert 只做结构化计划，不承接 general。
- General Expert 独立服务，不访问业务工具。
- Safety 一票否决；Coordinator 汇总后做安全检查。

## 6. 第一份可执行计划

Phase 0 已拆成详细任务：

[2026-11-10-multi-agent-phase0-memory-service.md](2026-11-10-multi-agent-phase0-memory-service.md)

Phase 1 已拆成详细任务并完成实现：

[2026-11-10-multi-agent-phase1-coordinator-data-general.md](2026-11-10-multi-agent-phase1-coordinator-data-general.md)

Phase 2 已拆成详细任务并完成实现：

[2026-11-10-multi-agent-phase2-safety-training.md](2026-11-10-multi-agent-phase2-safety-training.md)

Phase 3 已拆成详细任务并完成实现：

[2026-11-10-multi-agent-phase3-outbox-observability.md](2026-11-10-multi-agent-phase3-outbox-observability.md)

Phase 4 已拆成详细任务并完成实现（Compose 覆盖 Agent 多服务栈；Java/前端仍不在 Compose）：

[2026-11-10-multi-agent-phase4-compose.md](2026-11-10-multi-agent-phase4-compose.md)
