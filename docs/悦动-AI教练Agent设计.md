# 悦动 · AI 运动教练 Agent 设计

> 关联文档：[微服务详细设计](悦动-微服务详细设计.md) · [接口文档](悦动-接口文档.md) · [前端设计](悦动-前端设计.md)

---

## 1. 定位

AI 运动教练是悦动平台的只读 Agent：

- 查询今日积分、赛季排名
- 查询最近运动记录
- 查询积分规则
- 搜索运动商品
- 检索训练知识库并给建议

首期不做写操作，避免 Agent 自动修改积分、订单或用户数据。

## 2. 技术栈

- Python 3.11
- FastAPI + Uvicorn
- DeepSeek OpenAI 兼容接口（`deepseek-flash`）
- Chroma 本地向量库
- httpx 调用悦动 Gateway
- Vue 3 聊天页面

## 3. 架构

```text
Vue /assistant
  |
  v
yuedong-agent :8090 (FastAPI)
  |-- DeepSeek Chat Completions
  |     |-- tools: get_today_points / get_my_rank / get_leaderboard
  |     |-- list_sport_records / get_sport_rules
  |     |-- search_products / search_knowledge
  |-- Chroma 知识库
  |-- httpx -> yuedong Gateway :8080（使用当前用户 JWT）
```

Agent 使用用户登录 token 调用 Gateway，不直接访问数据库，权限边界与前端一致。

## 4. Agent Loop

```text
system prompt + user message
  -> LLM
  -> 有 tool_calls?
       执行工具
       把 observation 追加到 messages
       继续下一轮
  -> 无 tool_calls
       返回最终回答
```

约束：

- 最大 5 步
- 请求超时 30 秒
- 工具白名单
- 工具失败不编造，回答中说明
- 只读，不提供写工具

## 5. 工具

| 工具 | 数据来源 |
|---|---|
| `get_today_points` | `/api/points/today` |
| `get_my_rank` | `/api/boards/total/my-rank` |
| `get_leaderboard` | `/api/boards/total` |
| `list_sport_records` | `/api/sport/records/page` |
| `get_sport_rules` | `/api/sport/rules` |
| `search_products` | `/api/products/page` |
| `search_knowledge` | Chroma |

## 6. RAG

知识库文件：

- `agent/knowledge/sport-rules.md`
- `agent/knowledge/training-guide.md`
- `agent/knowledge/faq.md`

处理：

- 按空行和标题切块，单块最多 900 字符
- Chroma 持久化到 `agent/data/chroma`
- 检索返回 `content/source/distance`
- 回答要求引用知识库来源

启动时自动检查并入库；也可以手动执行：

```bash
uv run python scripts/ingest.py
```

## 7. 评测

数据集：`agent/eval/questions.json`  
执行：`uv run python eval/run_eval.py`

评测维度：

- 是否调用了期望工具
- 是否出现多步工具调用
- 回答是否基于工具结果

当前结果：`6/6 passed`。

## 8. 安全边界

- Agent 只使用只读工具
- 用户 token 只存在请求上下文，不写日志
- `.env`、`.venv`、Chroma 数据不提交 Git
- 工具不接收任意 SQL/URL
- 训练建议不替代医生或专业教练

## 9. 当前限制与下一步

1. 当前使用 Chroma 默认英文 embedding，中文语义检索后续可切换 `bge-small-zh`。
2. 当前是同步 JSON 返回，后续可改 SSE 流式输出。
3. 当前工具直接在 FastAPI 内实现，后续可抽成独立 `yuedong-mcp`。
4. 写工具（创建训练计划、下单）需要二次确认和审计日志。
5. 需要补充真实用户问题集和更完整的评测指标。
