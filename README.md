# 悦动（Yuedong）· 运动打卡、积分激励与 AI 运动教练平台

面向运动爱好者的综合性全栈平台，融合 **运动打卡、积分账本、BitMap 签到、ZSet 赛季榜、高并发电商商城（商品 / 优惠券 / 独立库存秒杀）** 以及 **单进程真流式 AI 运动教练（v2.0）**。

---

## 核心特性

- **微服务架构与高可用治理**：Spring Cloud Gateway 统一收口，防伪造 JWT 鉴权 + Redis 毫秒级吊销水位线、自愈式 Lua IP 限流、秒杀用户级冷却限流。
- **可靠事件驱动与积分账本**：运动打卡通过事务发件箱（`mq_outbox`）批量流水线投递 RabbitMQ；积分服务采用不可变账本（Append-Only Ledger）+ Hash Lua 日上限裁剪 + 乱序墓碑拦截；签到走 BitMap 位运算与凌晨游标对账；赛季榜走 ZSet 容灾降级与 Top 100 冷热归档。
- **高并发商城、优惠券与秒杀**：商品分类「逻辑过期 + 异步重建」、商品详情「静动分离 + 双重检查锁」、秒杀与领券零 DB 读 + 本机售罄挡板 + Pipeline 批读 + **纯 Redis 单次 Lua 热路径受理（幂等/限购/预扣/在途台账零 DB 写与零行锁）** + `SingleFlight` 缓存缺失防击穿 + Confirm/Return/DLQ/超时扫表触发 `PurchaseRecovery` 绝对值并发安全校准 + 15 分钟延迟队列自动关单。
- **AI 运动教练 v2.0（`yuedong-coach 2.0`）**：轻量级单进程 FastAPI 引擎（零 PG / 零外置向量库 / 零 Agent 侧 MQ），内置每用户 Markdown 沙箱工作区、零 Token 开场脉搏（`/agent/pulse`）、DeepSeek Prefix KV Cache 分层上下文、4 组 17 个多轮上下文路由工具（含候选商品指代解析与话题切换退出）、混合 RAG（BM25 + 语义向量 + RRF + 精排）、3 道确定性 Pre-Write 安全 Hook（伤病禁忌自愈、防提示词注入、3 层 6h 防拆单/截断）、L2 Action Ticket 人机确认闭环、后台两阶段 Map-Reduce 闲置记忆整理与自动化 Eval 评测体系。

---

## 技术栈

| 层级 | 核心技术 |
|---|---|
| **Java 微服务** | Java 17、Spring Boot 3.2.5、Spring Cloud 2023、Spring Cloud Alibaba（Nacos）、OpenFeign、MyBatis-Plus、Spring Security Crypto + JJWT |
| **数据与缓存** | MySQL 8.x（四独立业务库、十九表）、Redis 7 + Redisson + Caffeine + Lua 脚本、RabbitMQ 3.x（Topic / TTL / DLX）、阿里云 OSS |
| **AI 运动教练 v2.0** | Python 3.11+、FastAPI、Uvicorn、httpx、OpenAI SDK（DeepSeek 流式）、PyYAML、文件级 Markdown 沙箱工作区（`coach_data/`） |
| **前端** | Vue 3、Vite、Element Plus、Pinia、Vue Router |

---

## 服务与模块总览

| 模块 / 服务 | 端口 | 核心职责 |
|---|---|---|
| `yuedong-common` | Jar 库 | 统一响应体 `R<T>`、分页 `PageDTO`、错误码 `ErrorCode`、`JwtUtils`、`UserContextFilter` |
| `yuedong-api` | Jar 库 | 跨服务契约：OpenFeign `UserClient`（含降级）与运动事件 DTO |
| `yuedong-gateway` | `8080` | 唯一外部入口：Lua IP 限流 → 防伪造 JWT 与 Redis 吊销校验 → 秒杀 2s 冷却限流 → 路由转发 |
| `yuedong-user` | `8081` | 注册登录、BCrypt 密码、头像 OSS 上传、改密/封禁后写 Redis 吊销水位线、内部批量用户查询 |
| `yuedong-sport` | `8082` | 自定义运动维护（有记录禁删改名）、运动打卡 CRUD、`mq_outbox` 事务发件箱批量投递 |
| `yuedong-points` | `8083` | 消费运动事件计分与冲正（Lua 日上限 + 乱序墓碑）、BitMap 签到与对账、赛季与 ZSet 榜单 |
| `yuedong-product` | `8084` | 商品分类/列表/详情多级缓存、原子调库存、优惠券预热与抢券、秒杀削峰落库、订单支付与超时关单 |
| `agent` (`yuedong-coach 2.0`) | `8090` | 单进程真流式 AI 运动教练：脉搏、17 工具渐进挂载、Pre-Write 安全 Hook、L2 票据确认、Markdown 沙箱与闲置记忆整理 |
| `yuedong-web` | `5173` | Vue 3 + Element Plus 前端（用户端 + 管理后台 + AI 教练工作台与档案夹） |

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
  ├── /api/products, /api/orders, /api/seckill,    ──▶ yuedong-product (:8084) ──▶ MySQL yuedong_product + Caffeine/Redis/Lua + RabbitMQ
  │   /api/user-coupons, /api/admin/**
  └── /agent/**                                    ──▶ yuedong-coach   (:8090) ──▶ Markdown 沙箱 (coach_data/users/{uid})
                                                             │                      + 静态知识库 (agent/knowledge/*.md)
                                                             └── gateway_client (透传 Bearer Token 回调 Gateway :8080)
```

---

## 性能压测与 AI 评测实测

### 1. 高并发压测与并发一致性（JMeter 5.6.3 + MySQL 8.0 · 单机实测）

| 压测场景 | 压测条件 | 实测吞吐 / 耗时 | 关键延迟 | 一致性与错误率 |
|---|---|---|---|---|
| **同步下单基线 vs 纯 Redis 有效秒杀** | 200 并发 / 单商品热点行锁 vs 100% 穿透 Lua + MQ 有效预扣（5,000 单） | **389 → 1,435 QPS**（稳态，约 3.7x） | P99 **787 ms → 202 ms**（-74.3%） | **0.0% 错误**；5,000 单 26.3s 全落库（190 TPS，0 失败） |
| **20:1 合理高竞争抢购** | 200 并发 / 20,000 用户抢 1,000 库存 | **6,412.3 QPS** | P50 **15 ms** / P99 **96 ms** | **0.0% 错误**；落库恰好 **1,000 单**、零超卖零漏单 |
| **20 万流水建榜与降级对照** | 200,000 积分流水 / 10,000 用户（`EXPLAIN ANALYZE` 5 次中位数） | 降级查榜 **~1s → 0.03–0.36 ms**<br>全量建榜 **931 ms → 5.1 ms** | — | 赛季总分表替代大流水 `GROUP BY` |
| **Redis ZSet 赛季榜单（1 万用户）** | 200 并发 / 30s 稳态（80% 前 5 页热榜 + 20% 随机翻页） | **5,412.2 QPS** | Avg **36.8 ms** / P99 **55 ms** | **0.0% 错误**（100 并发 4,966.8 QPS，P99 50 ms） |
| **并发重建集成测试** | 60 用户抢 20 库存 + 3 并发 `rebuildInventory` | — | — | **5/5 通过**：验证并发重建零丢在途预扣、2min 僵尸自愈 |

完整压测环境、账实核对明细与复现命令见 [性能压测与并发正确性报告](docs/benchmark-report.md)。

### 2. AI 运动教练与混合 RAG 评测（`deepseek-flash` 真机实测）

| 评测维度 | 基线方案 | 优化方案（当前默认） | 核心提升 |
|---|---|---|---|
| **多轮工具路由（18 轮）** | `keyword`：准确率 61.1% / 指代 0% | `context`：准确率 **100.0%** / 指代 **100.0%** | 路由准确率 **+38.9pp**，否定切题防误挂 **100%** |
| **混合知识检索（70 查询）** | `legacy_bigram`：R@3 91.4% / MRR 0.893 | `hybrid_rerank`：R@1 **97.1%** / R@3 **100%** / MRR **0.983** | Recall@3 **+8.6pp**，Src@3 **100%**，延迟 **0.56 ms** |
| **真实模型端到端（18 任务）** | `keyword`：多轮导购 25% / TTFT 4387ms | `context`：多轮导购 **100%** / TTFT **3769ms** | 多轮导购 **+75pp**，**TTFT -14.1%**，安全合规 **100%** |

完整消融表与失败样例分析见 [AI 教练与混合 RAG 评测报告](docs/eval-report.md)。

---

## 页面预览

| 登录 | 首页总览 |
|---|---|
| ![登录](docs/images/login.png) | ![首页](docs/images/dashboard.png) |

| 运动记录 | 运动商城与秒杀 |
|---|---|
| ![运动记录](docs/images/sport-records.png) | ![商城](docs/images/mall.png) |

| AI 运动教练 v2.0（脉搏胶囊 / 流式工具 / 教练档案夹） |
|---|
| ![AI 教练](docs/images/assistant.png) |

---

## 设计与架构文档

仓库 `docs/` 下维护 5 份精简、权威的文档（与当前最新源码保持同步）：

- [系统架构、缓存与消息拓扑设计](docs/architecture.md) — 微服务职责、网关过滤链、Caffeine + Redis 多级缓存、Lua 原子脚本、RabbitMQ 拓扑与定时任务
- [数据库、接口契约与核心业务流程](docs/api-and-database.md) — MySQL 四库十九表 DDL 语义、全量 REST/SSE/Feign 接口表、五大核心业务闭环剖析
- [性能压测与并发正确性报告](docs/benchmark-report.md) — JMeter 5.6.3 高并发压测（1.9 万 QPS）、1,000 单账实核对与 60 并发+3 并发重建集成测试记录
- [AI 运动教练 v2.0 架构设计](docs/ai-coach-v2.md) — 文件级 Markdown 沙箱、零 Token 脉搏、Prefix KV Cache、多轮上下文工具路由、混合 RAG、Pre-Write 安全 Hook、L2 Action Ticket 与两阶段记忆整理
- [AI 教练与混合 RAG 评测报告](docs/eval-report.md) — 多轮路由离线评测、5 策略 RAG 消融与真实 DeepSeek 端到端对比基线
- 建表、增量升级与初始化 SQL：[docs/sql/yuedong-schema.sql](docs/sql/yuedong-schema.sql)、[docs/sql/upgrade-20261216.sql](docs/sql/upgrade-20261216.sql)、[docs/sql/phase2-seed.sql](docs/sql/phase2-seed.sql)

---

## 快速启动

### 1. 基础中间件
确保以下 4 个中间件已启动（AI 教练 v2.0 已不再需要 PostgreSQL）：

| 组件 | 默认地址 | 用途 |
|---|---|---|
| MySQL 8.x | `127.0.0.1:3306` | 四业务库（`yuedong_user / sport / points / product`） |
| Redis 7.x | `127.0.0.1:6379` | 限流、Token 吊销水位线、BitMap 签到、ZSet 榜、秒杀/领券/商品缓存 |
| RabbitMQ 3.x | `127.0.0.1:5672`（管理端 `15672`） | 运动计分、秒杀异步落库与 15 分钟延迟关单、优惠券异步发券 |
| Nacos | `127.0.0.1:8848/nacos/` | Java 微服务注册与发现 |

### 2. 初始化 MySQL 数据库
```bash
# 全新环境：执行全量 19 表建表脚本 + 种子数据
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/yuedong-schema.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/phase2-seed.sql

# 存量老库（15 表）升级至 19 表：执行增量升级脚本
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/upgrade-20261216.sql
```

### 3. 启动 Java 微服务集群
> 本地密钥配置：可通过环境变量（`MYSQL_PASSWORD`、`REDIS_PASSWORD`、`RABBITMQ_PASSWORD`）传入，或在各服务 `src/main/resources/` 下新建 `application-local.yml`（已被 `.gitignore` 忽略）覆盖本地连接密码。

```bash
# 编译打包
mvn -DskipTests package

# 按顺序启动五个 Java 服务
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

### 4. 启动 AI 运动教练 v2.0（两种方式任选其一）

**方式 A：本地 Python 启动（推荐开发联调）**
```bash
cd agent
copy .env.example .env    # 填写 DEEPSEEK_API_KEY
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8090
```

**方式 B：Docker Compose 容器化启动**
```bash
cp .env.compose.example .env.compose
# 编辑 .env.compose 填写 DEEPSEEK_API_KEY
docker compose --env-file .env.compose up -d --build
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

## 测试与验证

```bash
# 1. Java 全模块单元测试（纯单测，不依赖外部中间件）
mvn test "-Dsurefire.failIfNoSpecifiedTests=false" "-Dtest=!*ConcurrencyTest"

# 1b. 秒杀/领券真实中间件并发集成测试（需本地 MySQL 19 表、Redis、RabbitMQ 在线，且勿与旧 product 进程抢队列）
# PowerShell:
#   $env:YD_INTEGRATION='true'; $env:YD_REDIS_INTEGRATION='true'
#   mvn -pl yuedong-product -am test "-Dtest=PurchaseLedgerConcurrencyTest,PurchaseLuaScriptTest" "-Dsurefire.failIfNoSpecifiedTests=false"

# 2. AI 教练 v2.0 单元测试（沙箱隔离 / Pre-Write Hook / L2 票据 / 记忆生命周期 / API）
cd agent && uv run pytest -q

# 3. Java 全链路冒烟测试（需业务服务与网关在线）
bash scripts/smoke-test.sh

# 4. Agent CI 本地校验（单测 + 字节码编译 + Compose 配置校验）
bash scripts/ci.sh
```
