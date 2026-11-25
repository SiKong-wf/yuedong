# 悦动 · Code Wiki

本目录是「悦动 · 运动打卡与积分平台」的代码级 Wiki，面向需要快速理解、二次开发、联调排障的工程同学。内容按「总览 → 分层模块 → 数据与契约 → 运行与测试」组织，每篇都可以单独阅读。

## 文档索引

| 编号 | 文档 | 内容摘要 | 适合读者 |
|---|---|---|---|
| 01 | [项目概览与技术栈](01-项目概览与技术栈.md) | 业务定位、功能清单、仓库结构、技术栈版本、关键术语 | 所有人 |
| 02 | [整体架构与调用链路](02-整体架构与调用链路.md) | 服务拓扑、端口、请求链路、MQ/Outbox 链路、存储划分、安全边界、可观测性 | 所有人 |
| 03 | [公共模块 common 与 api](03-公共模块-common与api.md) | 统一响应体、异常体系、JWT、用户上下文、分页模型、Feign 客户端、事件 DTO | 后端 |
| 04 | [网关 gateway](04-网关-gateway.md) | 路由表、JWT 校验、管理员校验、限流、身份头清理、CORS | 后端 / 运维 |
| 05 | [用户服务 user](05-用户服务-user.md) | 登录注册、JWT 签发、当前用户、内部批量查询 | 后端 |
| 06 | [运动服务 sport](06-运动服务-sport.md) | 运动类型/积分规则、记录提交、积分计算、审核、RabbitMQ 事件 | 后端 |
| 07 | [积分服务 points](07-积分服务-points.md) | 积分账本、日上限 Lua、签到 BitMap、赛季榜 ZSet、榜单重建 | 后端 |
| 08 | [商品服务 product](08-商品服务-product.md) | 商品、优惠券、订单状态机、库存/优惠券并发控制、超时关单 | 后端 |
| 09 | [AI 教练 Agent 总览](09-AI教练Agent总览.md) | Coordinator 生命周期、规则/LLM 路由、五条专家链路、SSE 协议、租约 | AI / 后端 |
| 10 | [Memory 服务与记忆体系](10-Memory服务与记忆体系.md) | 会话/消息/租约、L1 上下文、记忆抽取与校验、摘要、任务 worker、归档、Outbox | AI / 后端 |
| 11 | [专家服务与 MCP 工具](11-专家服务与MCP工具.md) | MCP 工具清单、Data/General/Safety/Training 专家、安全兜底、公共 HTTP 基础设施 | AI / 后端 |
| 12 | [前端 yuedong-web](12-前端-web.md) | Vue 3 工程结构、路由守卫、请求封装、API 分组、页面清单、SSE 渲染 | 前端 |
| 13 | [数据模型与消息契约](13-数据模型与消息契约.md) | MySQL 四库表结构要点、PostgreSQL Agent 表、Redis Key、MQ 拓扑、HTTP 契约 | 所有人 |
| 14 | [运行、部署与测试](14-运行部署与测试.md) | 本地中间件、数据库初始化、启动顺序、Docker Compose、CI、pytest/评测/冒烟 | 所有人 |
| 15 | [依赖关系与工程约定](15-依赖关系与工程约定.md) | 模块依赖图、跨模块契约、幂等/事务/隔离约定、扩展指南、风险清单 | 所有人 |

## 推荐阅读路径

- **第一次接触项目**：01 → 02 → 14，先跑起来，再回看代码。
- **做 Java 业务开发**：03 → 04 → 05/06/07/08 → 13。
- **做 AI / Agent 开发**：09 → 10 → 11 → 13（Agent 部分）→ 14（Agent 启动与测试）。
- **做前端开发**：01 → 02（接口链路）→ 12 → 04（网关鉴权）。
- **联调排障**：02（链路）→ 13（契约）→ 14（启动与冒烟、故障排查）。

## 仓库模块速查

```text
yuedong
├── yuedong-common   # 统一响应/异常/JWT/用户上下文/分页
├── yuedong-api      # Feign 客户端、共享 DTO、MQ 事件契约
├── yuedong-gateway  # Spring Cloud Gateway：路由、JWT、限流（8080）
├── yuedong-user     # 用户与认证（8081）
├── yuedong-sport    # 运动记录与审核（8082）
├── yuedong-points   # 积分、签到、赛季榜（8083）
├── yuedong-product  # 商品、优惠券、订单（8084）
├── agent            # Python Agent：Coordinator + Memory + 专家 + MCP（8090-8096）
├── yuedong-web      # Vue 3 + Element Plus 前端（5173）
├── docs             # 设计文档、SQL、本 Wiki
└── scripts          # 冒烟测试、CI 辅助脚本
```

## 文档约定

- 代码位置使用「仓库相对路径」描述，例如 `yuedong-sport/src/main/java/com/yuedong/sport/service/SportService.java`。
- 接口路径默认写**对外经网关的路径**（如 `POST /api/orders`）；服务内部路径会额外标注。
- “必须 / 不允许 / 幂等 / 事务边界”等字样代表代码中已经落地的工程约束，修改前请先阅读对应实现。
- 文中数字（端口、阈值、重试次数）均来自源码与配置，若与 `README.md` 不一致，以源码为准。

## 相关文档

- 业务与设计文档：`docs/悦动-*.md`
- 数据库 DDL：`docs/sql/yuedong-schema.sql`
- 根目录说明：`README.md`
- Agent 分阶段设计：`docs/superpowers/specs`、`docs/superpowers/plans`
