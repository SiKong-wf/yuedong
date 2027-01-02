# 悦动（Yuedong）· 运动打卡、积分激励与 AI 运动教练平台

面向运动爱好者的综合性全栈平台，融合 **运动打卡、积分账本、BitMap 签到、ZSet 赛季榜、高并发电商商城（商品 / 优惠券 / 独立库存秒杀）** 以及 **无状态真流式 AI 运动教练（v2.1）**。

---

## 核心特性

- **微服务架构与高可用治理**：Spring Cloud Gateway 统一收口，防伪造 JWT 鉴权 + Redis 毫秒级吊销水位线、按用户名连续失败锁定、边缘防洪 + 身份优先 6 级 Lua 令牌桶、常量时间 `X-Internal-Source-Token` 内部回源防误杀（需同携 Bearer 且转发前强制剥离）、秒杀/领券用户级冷却限流。
- **可靠事件驱动与积分账本**：运动打卡通过事务发件箱（`mq_outbox`）`FOR UPDATE SKIP LOCKED` 短事务批量认领 + 流水线投递 RabbitMQ；积分服务采用不可变账本（Append-Only Ledger）+ `user_season_points` 赛季汇总表 + Hash Lua 日上限裁剪 + 乱序墓碑拦截；签到走 BitMap（次月 1 号 `06:00~08:00` 离散过期）+ 凌晨游标对账与分批清理；赛季榜走 ZSet 容灾降级与不可变 Top 100 归档快照。
- **高并发商城、优惠券与秒杀**：独立装配 `org.redisson:redisson` 恢复原生 Lettuce 连接池；商品分类「逻辑过期 + 异步重建」、商品详情「Redisson 布隆过滤器 + 60s 空值哨兵 + 静动分离 + 库存轻查询 SingleFlight + Redis Pub/Sub 跨节点 L1 失效」；秒杀与领券零 DB 读 + HMAC `pt1.*` 防伪请求令牌与首次售罄时间戳挡板时间窗验签 + **纯 Redis 单次 Lua 热路径受理（幂等/限购/预扣/在途台账零 DB 写与零行锁）** + Confirm/Return/DLQ/超时扫表触发 `PurchaseRecovery` 绝对值并发安全校准 + 15 分钟延迟队列自动关单。
- **AI 运动教练 v2.1（`yuedong-coach 2.1`）**：无状态真流式 FastAPI 引擎（动态数据全量迁至 MySQL 8 `yuedong_coach` 14 表 + Redis 7 协调层，支持多实例水平扩展与 20s 预摘流 / 60s 在途 SSE 优雅停机排水）、零 Token 开场脉搏（`/agent/pulse`，3s 防连点缓存）、DeepSeek Prefix KV Cache 四层上下文与滚动 `/compact`、数据库驱动 `coach_tool_registry` 延迟加载（6 核心 + 3 元工具，静态工具定义 Token 税 -58%）、白名单 `coach_tool_result` 外置回查、双模式混合 RAG（离线默认纯 `jieba` BM25 / 线上异步百炼真混合 `hybrid_api_rerank`，支持条件触发精排、高危医疗意图 0ms 前置短路与 Small-to-Big 父上下文回捞）、4 道确定性安全 Hook、L2 Action Ticket 人机确认闭环（接入 `pt1.*` 防伪令牌与超时复用）、Redis 增量脏用户队列 + 有界并发 Map-Reduce 记忆整理，以及前端本地 FIFO 排队发送、停止生成与超时/忙碌态保护。

---

## 技术栈

| 层级 | 核心技术 |
|---|---|
| **Java 微服务** | Java 17、Spring Boot 3.2.5、Spring Cloud 2023、Spring Cloud Alibaba（Nacos）、OpenFeign、MyBatis-Plus、Spring Security Crypto + JJWT |
| **数据与缓存** | MySQL 8.x（4 业务库 20 表 + AI 教练独立库 `yuedong_coach` 14 表，共 5 库 34 表）、Redis 7 + 独立 `Redisson` + Caffeine + Lua 脚本、RabbitMQ 3.x（Topic / TTL / DLX）、阿里云 OSS |
| **AI 运动教练 v2.1** | Python 3.11+、FastAPI、Uvicorn（优雅排水）、SQLAlchemy 2 Async + `aiomysql` + Alembic、Redis Async、httpx、OpenAI SDK（DeepSeek 流式）、jieba、PyYAML、MCP（可选 `yuedong-ops-mcp`） |
| **前端** | Vue 3、Vite、Element Plus、Pinia、Vue Router |

---

## 服务与模块总览

| 模块 / 服务 | 端口 | 核心职责 |
|---|---|---|
| `yuedong-common` | Jar 库 | 统一响应体 `R<T>`、分页 `PageDTO`、错误码 `ErrorCode`、`JwtUtils`、`UserContextFilter` |
| `yuedong-api` | Jar 库 | 跨服务契约：OpenFeign `UserClient`（含降级）与运动事件 DTO |
| `yuedong-gateway` | `8080` | 唯一外部入口：边缘 IP 防洪（含内部源令牌验签）→ 防伪造 JWT 与 Redis 吊销校验 → 身份优先 6 级限流 → 秒杀/领券 2s 冷却限流 |
| `yuedong-user` | `8081` | 注册登录（按用户名连续失败锁定）、BCrypt 密码、头像 OSS 上传、改密/封禁后写 Redis 吊销水位线、内部批量用户查询 |
| `yuedong-sport` | `8082` | 自定义运动维护（有记录禁删改名）、运动打卡 CRUD、`mq_outbox` `SKIP LOCKED` 批量流水线投递 |
| `yuedong-points` | `8083` | 消费运动事件计分与冲正（Lua 日上限 + 乱序墓碑 + 赛季汇总表）、BitMap 签到与对账清理、赛季与 ZSet 榜单及不可变归档 |
| `yuedong-product` | `8084` | 商品布隆防穿透 + 多级缓存 + Pub/Sub 失效、原子调库存、防伪令牌签发、优惠券与秒杀削峰落库、订单支付与超时关单 |
| `agent` (`yuedong-coach 2.1`) | `8090` | 无状态真流式 AI 运动教练：MySQL+Redis 持久层、DB 驱动延迟加载工具、白名单结果外置回查、4 道安全 Hook、L2 确认卡、增量记忆整理与 Trace v1 / Ops MCP |
| `yuedong-web` | `5173` | Vue 3 + Element Plus 前端（用户端 + 管理后台 + AI 教练工作台：脉搏、流式队列、停止生成、`/compact` 压缩与健康/档案抽屉） |

---

## 系统架构

```text
Browser (Vue 3 :5173)
  │
  ▼
yuedong-gateway (:8080 · WebFlux)
  ├── /api/auth, /api/user, /api/admin/users       ──▶ yuedong-user    (:8081) ──▶ MySQL yuedong_user + Redis + OSS
  ├── /api/sport, /api/admin/records               ──▶ yuedong-sport   (:8082) ──▶ MySQL yuedong_sport + mq_outbox
  │                                                          │ (RabbitMQ: yuedong.sport.topic)
  │                                                          ▼
  ├── /api/points, /api/sign-records, /api/boards  ──▶ yuedong-points  (:8083) ──▶ MySQL yuedong_points + Redis(BitMap/ZSet/Lua)
  │                                                          └── OpenFeign (/internal/users) ──▶ yuedong-user
  ├── /api/products, /api/orders, /api/seckill,    ──▶ yuedong-product (:8084) ──▶ MySQL yuedong_product + Caffeine/Redisson/Redis/Lua + RabbitMQ
  │   /api/user-coupons, /api/admin/**
  └── /agent/**                                    ──▶ yuedong-coach   (:8090) ──▶ MySQL yuedong_coach (14表) + Redis 7 (yuedong:coach:*)
                                                             │                      + 静态知识库 (agent/knowledge/*.md)
                                                             └── gateway_client (透传 Bearer + X-Internal-Source-Token 回调 Gateway :8080)
```

---

## 性能压测与 AI 评测实测

### 1. 高并发压测与并发一致性（JMeter 5.6.3 + MySQL 8.0 · 单机实测）

| 压测场景 | 压测条件 | 实测吞吐 / 耗时 | 关键延迟 | 一致性与错误率 |
|---|---|---|---|---|
| **同步下单基线 vs 纯 Redis 有效秒杀** | 200 并发 / 单商品热点行锁 vs 100% 穿透 Lua + MQ 有效预扣（5,000 单） | **389 → 1,435 QPS**（稳态，约 3.7x） | P99 **787 ms → 202 ms**（-74.3%） | **0.0% 错误**；5,000 单 26.3s 全落库（190 TPS，0 失败） |
| **20:1 合理高竞争抢购** | 200 并发 / 20,000 用户抢 1,000 库存 | **6,412.3 QPS** | P50 **15 ms** / P99 **96 ms** | **0.0% 错误**；落库恰好 **1,000 单**、零超卖零漏单 |
| **20 万流水建榜与降级对照** | 200,000 积分流水 / 10,000 用户（`EXPLAIN ANALYZE` 5 次中位数） | 降级查榜 **~1s → 0.03–0.36 ms**<br>全量建榜 **931 ms → 5.1 ms** | — | `user_season_points` 汇总表替代大流水 `GROUP BY` |
| **Redis ZSet 赛季榜单（1 万用户）** | 200 并发 / 30s 稳态（80% 前 5 页热榜 + 20% 随机翻页） | **5,412.2 QPS** | Avg **36.8 ms** / P99 **55 ms** | **0.0% 错误**（100 并发 4,966.8 QPS，P99 50 ms） |
| **并发重建集成测试** | 60 用户抢 20 库存 + 3 并发 `rebuildInventory` | — | — | **5/5 通过**：验证并发重建零丢在途预扣、2min 僵尸自愈 |

完整压测环境、账实核对明细与复现命令见 [性能压测与并发正确性报告](docs/benchmark-report.md)。

### 2. AI 运动教练与混合 RAG 评测（`2027-01-01` 280 题双模式复测）

| 评测维度 | 基线方案 | 目标 / 线上方案 | 核心提升 |
|---|---|---|---|
| **工具延迟加载（18 轮离线实测）** | `full`：17 工具 / **3,448 Token/轮** | `deferred`（默认）：**9 工具**（6 核心 + 3 元工具）/ **1,448 Token/轮** | 静态工具定义 Token 税 **-58.0%**，L1 目录字节级稳定护住 KV Cache |
| **混合知识检索（280 题：180 域内 + 60 域外 + 40 边界）** | `bm25`（离线默认）：R@1 90.0% / R@3 96.1% / MRR 0.929（口语难题 R@1 84.3%，延迟 0.16 ms） | `hybrid_api_rerank`（异步百炼）：R@1 **98.3%** / R@3 **100%** / MRR **0.992**（口语难题 R@1 **97.8%**） | R@1 **+8.3pp**（口语难题 **+13.5pp**），Src@3 **100%**，条件跳过精排 **43.3%**，域外拒答 **98.3%** / 域内误拒 **0.6%** |

完整分难度消融表、拒答门控数据与 `2026-12-16` 历史真机端到端基线见 [AI 教练与混合 RAG 评测报告](docs/eval-report.md)；Trace v1、14 工具 Ops MCP 与 30 例 Triage Bench 评测见 [悦动 Copilot 工程与评测报告](docs/dsh-copilot-report.md)。

---

## 页面预览

| 登录 | 首页总览 |
|---|---|
| ![登录](docs/images/login.png) | ![首页](docs/images/dashboard.png) |

| 运动记录 | 运动商城与秒杀 |
|---|---|
| ![运动记录](docs/images/sport-records.png) | ![商城](docs/images/mall.png) |

| AI 运动教练（脉搏胶囊 / 流式工具 / 健康与档案抽屉） |
|---|
| ![AI 教练](docs/images/assistant.png) |

---

## 设计与架构文档

仓库 `docs/` 下维护 6 份核心文档与 5 份 SQL 脚本：

- [系统架构、缓存与消息拓扑设计](docs/architecture.md) — 微服务职责、网关过滤链、Redisson 布隆过滤器与多级缓存、Pub/Sub 失效、防伪令牌与 Lua 原子脚本、RabbitMQ 拓扑与定时任务
- [数据库、接口契约与核心业务流程](docs/api-and-database.md) — MySQL 四业务库二十表 DDL 语义、全量 REST/Feign 接口表、五大核心业务闭环剖析
- [AI 运动教练（v2.1）架构设计](docs/ai-coach-v2.md) — 无状态 MySQL (`yuedong_coach` 14 表) + Redis 7 持久层、DB 驱动延迟加载工具目录、白名单结果外置回查、4 道安全 Hook、L2 确认闭环与增量记忆生命周期
- [性能压测与并发正确性报告](docs/benchmark-report.md) — JMeter 5.6.3 高并发压测、1,000 单账实核对、20 万流水汇总表加速与并发重建集成测试记录
- [AI 教练与混合 RAG 评测报告](docs/eval-report.md) — `full / deferred` 工具 Token 税对照、280 题双模式 RAG（纯 `bm25` vs 异步百炼 `hybrid_api_rerank`）分难度消融与拒答门控、真机端到端历史基线
- [悦动 Copilot 工程与评测报告](docs/dsh-copilot-report.md) — Trace v1、14 工具 `yuedong-ops-mcp`、DeepSeek Harness 插件与 30 例 Triage Bench 评测
- SQL 脚本：[yuedong-schema.sql](docs/sql/yuedong-schema.sql)（全量 20 表）、[phase2-seed.sql](docs/sql/phase2-seed.sql)（演示数据）、[upgrade-20261216.sql](docs/sql/upgrade-20261216.sql)（15→19 表）、[upgrade-20261219.sql](docs/sql/upgrade-20261219.sql)（19→20 表）、[ops-readonly.sql](docs/sql/ops-readonly.sql)（Ops 只读授权）

---

## 快速启动

### 1. 基础中间件
确保以下 4 个中间件已启动：

| 组件 | 默认地址 | 用途 |
|---|---|---|
| MySQL 8.x | `127.0.0.1:3306` | 四业务库（`yuedong_user / sport / points / product`，20 表）+ AI 教练独立库（`yuedong_coach`，14 表） |
| Redis 7.x | `127.0.0.1:6379` | 限流、Token 吊销水位线、BitMap 签到、ZSet 榜、秒杀/领券/商品缓存与布隆过滤器、AI 教练锁与脏用户队列 |
| RabbitMQ 3.x | `127.0.0.1:5672`（管理端 `15672`） | 运动计分、秒杀异步落库与 15 分钟延迟关单、优惠券异步发券 |
| Nacos | `127.0.0.1:8848/nacos/` | Java 微服务注册与发现 |

### 2. 初始化 MySQL 数据库
```bash
# 全新环境：执行全量 20 表建表脚本 + 种子数据，并创建 AI 教练独立库
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/yuedong-schema.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/phase2-seed.sql
mysql --default-character-set=utf8mb4 -uroot -p -e "CREATE DATABASE IF NOT EXISTS yuedong_coach DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"

# 存量老库升级：按版本依次执行增量脚本
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/upgrade-20261216.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/upgrade-20261219.sql
```

### 3. 启动 Java 微服务集群
> 本地密钥配置：启动前须配置数据库/中间件密码（`MYSQL_PASSWORD`、`REDIS_PASSWORD`、`RABBITMQ_PASSWORD`）与两项**必配服务密钥**：`YUDONG_JWT_SECRET`（≥32 字节，网关与用户服务共用，并作为商品服务防伪令牌默认回退密钥，亦可单独配 `YUEDONG_PURCHASE_TOKEN_SECRET`）、`YUDONG_INTERNAL_TOKEN`（用户与积分服务内部 Feign 鉴权令牌）；可选配置 `ALIYUN_ACCESSKEY_ID` / `ALIYUN_ACCESSKEY_SECRET`（头像上传）与 `RATE_LIMIT_INTERNAL_SOURCE_TOKEN`（与 Agent 侧 `GATEWAY_INTERNAL_SOURCE_TOKEN` 对齐）。可通过环境变量传入，或在打包**之前**于各服务 `src/main/resources/` 下新建 `application-local.yml`（已被 `.gitignore` 忽略）覆盖。

```bash
# 编译打包
mvn -DskipTests package

# 在 5 个独立终端按顺序启动五个 Java 服务（或以后台进程运行）
java -jar yuedong-user/target/yuedong-user-1.0.0.jar
java -jar yuedong-sport/target/yuedong-sport-1.0.0.jar
java -jar yuedong-points/target/yuedong-points-1.0.0.jar
java -jar yuedong-product/target/yuedong-product-1.0.0.jar
java -jar yuedong-gateway/target/yuedong-gateway-1.0.0.jar
```

Swagger 接口调试入口：
- 用户服务：http://127.0.0.1:8081/swagger-ui/index.html
- 运动服务：http://127.0.0.1:8082/swagger-ui/index.html
- 积分服务：http://127.0.0.1:8083/swagger-ui/index.html
- 商品服务：http://127.0.0.1:8084/swagger-ui/index.html

### 4. 启动 AI 运动教练 v2.1（两种方式任选其一）

**方式 A：本地 Python 启动（推荐开发联调）**
```bash
cd agent
cp .env.example .env          # Windows CMD 可用 copy .env.example .env；填写 DEEPSEEK_API_KEY、MySQL / Redis 及可选外部 RAG API 配置
uv sync
uv run alembic upgrade head
uv run python -m app.server   # 带优雅停机排水入口（或开发热重载：uv run uvicorn app.main:app --host 127.0.0.1 --port 8090）
```

**方式 B：Docker Compose 容器化启动**
```bash
cp .env.compose.example .env.compose
# 编辑 .env.compose 填写 DEEPSEEK_API_KEY 与 MySQL / Redis 凭据（可选开启 RAG_MODE=hybrid_api_rerank）
docker compose --env-file .env.compose build
docker compose --env-file .env.compose run --rm coach alembic upgrade head   # 首次初始化 yuedong_coach 14 张表
docker compose --env-file .env.compose up -d
```
健康探针：`GET http://127.0.0.1:8090/agent/health`

### 5. 启动前端
```bash
cd yuedong-web
npm install
npm run dev
```
访问：http://localhost:5173 （AI 教练页：http://localhost:5173/assistant ）

### 默认演示账号
- 管理员：`admin` / `admin123`
- 普通用户：`user` / `user123`

---

## 测试、CI 与验证

仓库配置了 3 条 GitHub Actions 流水线：[java-ci.yml](.github/workflows/java-ci.yml)（7 模块单测 + MySQL/Redis/RabbitMQ 并发与 Lua 集成测试）、[agent-ci.yml](.github/workflows/agent-ci.yml)（MySQL 8 + Redis 7 持久化与全量单测 + 字节码 + Compose 校验）、[web-ci.yml](.github/workflows/web-ci.yml)（前端回归测试与生产构建）。

```bash
# 1. Java 全模块单元测试（纯单测，不依赖外部中间件）
mvn test "-Dsurefire.failIfNoSpecifiedTests=false" "-Dtest=!*ConcurrencyTest"

# 1b. 秒杀/领券真实中间件并发集成测试（需本地 MySQL 20 表、Redis、RabbitMQ 在线，且勿与旧 product 进程抢队列）
# PowerShell:
#   $env:YD_INTEGRATION='true'; $env:YD_REDIS_INTEGRATION='true'
#   mvn -pl yuedong-product -am test "-Dtest=PurchaseLedgerConcurrencyTest,PurchaseLuaScriptTest" "-Dsurefire.failIfNoSpecifiedTests=false"

# 2. AI 教练 v2.1 全量测试（需 MySQL 8 与 Redis 7 在线；覆盖持久层 / 延迟加载 / 外置回查 / 安全 Hook / 票据 / 记忆生命周期 / Ops MCP）
cd agent && uv run --extra ops pytest -q

# 3. 前端回归测试与生产构建
cd yuedong-web && npm test && npm run build

# 4. Java 全链路冒烟测试（需业务服务与网关在线）
bash scripts/smoke-test.sh

# 5. Agent CI 本地校验（单测 + 字节码编译 + Compose 配置校验）
bash scripts/ci.sh
```
