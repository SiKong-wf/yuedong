# 悦动（Yuedong）· 运动打卡、积分激励与 AI 运动教练平台

面向运动爱好者的综合性全栈平台，融合 **运动打卡、积分账本、BitMap 签到、ZSet 赛季榜、高并发电商商城（商品 / 优惠券 / 独立库存秒杀）** 以及 **单进程真流式 AI 运动教练（v2.0）**。

---

## 核心特性

- **微服务架构与高可用治理**：Spring Cloud Gateway 统一收口，防伪造 JWT 鉴权 + Redis 毫秒级吊销水位线、自愈式 Lua IP 限流、秒杀用户级冷却限流。
- **可靠事件驱动与积分账本**：运动打卡通过事务发件箱（`mq_outbox`）批量流水线投递 RabbitMQ；积分服务采用不可变账本（Append-Only Ledger）+ Hash Lua 日上限裁剪 + 乱序墓碑拦截；签到走 BitMap 位运算与凌晨游标对账；赛季榜走 ZSet 容灾降级与 Top 100 冷热归档。
- **高并发商城、优惠券与秒杀**：商品分类「逻辑过期 + 异步重建」、商品详情「静动分离 + 双重检查锁」、秒杀与领券零 DB 读 + 本机售罄挡板 + Pipeline 批读 + Lua 原子预扣 + Confirm/Return 与死信队列反向补偿 + 15 分钟延迟队列自动关单。
- **AI 运动教练 v2.0（`yuedong-coach 2.0`）**：轻量级单进程 FastAPI 引擎（零 PG / 零向量库 / 零 Agent 侧 MQ），内置每用户 Markdown 沙箱工作区、零 Token 开场脉搏（`/agent/pulse`）、DeepSeek Prefix KV Cache 分层上下文、4 组 17 个渐进式工具、确定性 Pre-Write 伤病红线 Hook、L2 Action Ticket 人机确认闭环，以及后台两阶段 Map-Reduce 闲置记忆整理。

---

## 技术栈

| 层级 | 核心技术 |
|---|---|
| **Java 微服务** | Java 17、Spring Boot 3.2.5、Spring Cloud 2023、Spring Cloud Alibaba（Nacos）、OpenFeign、MyBatis-Plus、Spring Security Crypto + JJWT |
| **数据与缓存** | MySQL 8.x（四独立业务库、十五表）、Redis 7 + Redisson + Caffeine + Lua 脚本、RabbitMQ 3.x（Topic / TTL / DLX）、阿里云 OSS |
| **AI 运动教练 v2.0** | Python 3.12、FastAPI、Uvicorn、httpx、OpenAI SDK（DeepSeek 流式）、PyYAML、文件级 Markdown 沙箱工作区（`coach_data/`） |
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

仓库 `docs/` 下维护 3 份精简、权威的文档（与当前最新源码保持同步）：

- [系统架构、缓存与消息拓扑设计](docs/architecture.md) — 微服务职责、网关过滤链、Caffeine + Redis 多级缓存、Lua 原子脚本、RabbitMQ 拓扑与定时任务
- [数据库、接口契约与核心业务流程](docs/api-and-database.md) — MySQL 四库十五表 DDL 语义、全量 REST/SSE/Feign 接口表、六大核心业务闭环剖析
- [AI 运动教练 v2.0 架构设计](docs/ai-coach-v2.md) — 文件级 Markdown 沙箱、零 Token 脉搏、Prefix KV Cache、17 工具分级、Pre-Write 安全 Hook、L2 Action Ticket 与两阶段记忆整理
- 建表与初始化 SQL：[docs/sql/yuedong-schema.sql](docs/sql/yuedong-schema.sql)、[docs/sql/phase2-seed.sql](docs/sql/phase2-seed.sql)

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
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/yuedong-schema.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/phase2-seed.sql
```

### 3. 启动 Java 微服务集群
```bash
# 编译打包
mvn -DskipTests package

# 按顺序启动，或直接双击根目录 day-start.bat 一键拉起全栈（中间件 + Java + AI 教练 + 前端）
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
# 或直接双击 agent\start-agent.bat
```

**方式 B：Docker Compose 容器化启动**
```bat
copy .env.compose.example .env.compose
:: 编辑 .env.compose 填写 DEEPSEEK_API_KEY
compose-up.bat
```
健康探针：`GET http://127.0.0.1:8090/agent/health`

### 5. 启动前端
```bash
cd yuedong-web
npm install
npm run dev
```
访问：http://localhost:5173 （AI 教练页：http://localhost:5173/assistant ）

> 也可以直接双击根目录 `day-start.bat`（支持端口幂等检测）一键拉起 Redis/RabbitMQ/Nacos、五个 Java 服务、单进程 AI 教练 v2.0 与前端。

### 默认演示账号
- 管理员：`admin` / `admin123`
- 普通用户：`user` / `user123`

---

## 测试与验证

```bash
# 1. Java 全模块单元测试（纯单测，不依赖外部中间件）
mvn test "-Dsurefire.failIfNoSpecifiedTests=false" "-Dtest=!*ConcurrencyTest"

# 2. AI 教练 v2.0 单元测试（沙箱隔离 / Pre-Write Hook / L2 票据 / 记忆生命周期 / API）
cd agent && uv run pytest -q

# 3. Java 全链路冒烟测试（需业务服务与网关在线）
bash scripts/smoke-test.sh

# 4. Agent CI 本地校验（单测 + 字节码编译 + Compose 配置校验）
bash scripts/ci.sh
```
