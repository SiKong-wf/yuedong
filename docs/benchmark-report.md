# 悦动（Yuedong）性能压测与并发正确性报告

- **压测日期**：`2026-12-25`
- **压测工具**：Apache JMeter `5.6.3`（Non-GUI 模式，HTTP/1.1 Keep-Alive）+ MySQL 8.0 `EXPLAIN ANALYZE`
- **测试环境**：Windows 11 本机全栈单机（16 逻辑核 / 13.7 GB 内存）、JDK 17、MySQL 8.0（4 业务库 20 表，含 `user_season_points`）、Redis 7、RabbitMQ 3.x、Nacos 2.2.3
- **统一规范**：被测服务均以标准 JVM 参数 `-Xms512m -Xmx1024m -XX:+UseG1GC` 启动，直连业务端口（`:8084` / `:8083`）通过 `X-User-Id` 注入独立测试身份以隔离网关限流干扰；压测前均执行 JVM 预热，采用独立压测 ID 段并在压测结束后全量清理。

---

## 1. 秒杀削峰对照压测与瓶颈调优（JMeter 5.6.3）

为避免高抢购比下售罄标记掩盖真实写链路能力，拆分为 **同步写库基线（1-A）**、**100% 有效预扣热路径（1-B）** 与 **20:1 合理高竞争抢购（1-C）** 三组对照；首轮压测中定位到 `redisson-spring-boot-starter` 抢占原生 Lettuce `RedisConnectionFactory`、Spring AMQP 默认 `cache.channel.size=25`、单线程消费及 Tomcat 默认 `accept-count=100` 瓶颈，通过改为纯 `org.redisson:redisson` 独立装配 `RedissonClient`（恢复 `StringRedisTemplate` 原生 Lettuce）、扩容 Channel 缓存至 256、消费并发 4–8 / `prefetch=50`、Hikari 32 及 `accept-count=500` 后复测：

| 实验组 | 目标接口 | 测试条件与规模 | 实测吞吐 (QPS) | 平均耗时 | P50 | P95 | P99 | HTTP 错误率 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| **1-A 热点同步下单基线** | `POST :8084/orders` | 200 并发 / 10,000 独立用户 / 10,000 库存（单商品热点行锁） | **389.2** | 484.2 ms | 478 ms | 671 ms | **787 ms** | **0.00%** |
| **1-B 有效秒杀（调优前）** | `POST :8084/seckill/{id}/order` | 200 并发 / 10,000 独立用户 / 10,000 库存（100% 穿透 Lua + MQ） | 1,146.1 | 144.1 ms | 142 ms | 317 ms | 376 ms | 0.00% |
| **1-B 有效秒杀（调优后 · 100 并发）** | `POST :8084/seckill/{id}/order` | 100 并发 / 5,000 独立用户 / 5,000 库存（100% 穿透 Lua + MQ，5,000 单 30.0s 全落库 / 166.8 TPS） | **882.2**（稳态） | 106.5 ms | 118 ms | 170 ms | **206 ms** | **0.00%** |
| **1-B 有效秒杀（调优后 · 200 并发）** | `POST :8084/seckill/{id}/order` | 200 并发 / 5,000 独立用户 / 5,000 库存（100% 穿透 Lua + MQ，5,000 单 26.3s 全落库 / **190.1 TPS**） | **1,434.6**（稳态）<br>1,360.9（含建连） | 92.5 ms | 99 ms | 187 ms | **202 ms** | **0.00%** |
| **1-C 20:1 高竞争抢购** | `POST :8084/seckill/{id}/order` | 200 并发 / 20,000 独立用户抢 1,000 库存（售罄后本地 Caffeine 标记拦截） | **6,412.3** | 19.3 ms | 15 ms | 49 ms | **96 ms** | **0.00%** |

> **关键结论**：在相同 200 并发、100% 有效下单条件下，调优后的纯 Redis Lua 异步受理较 MySQL 同步热点行锁写库，稳态吞吐由 **389.2 QPS 提升至 1,434.6 QPS（约 3.69x）**，**P99 延迟由 787 ms 降至 202 ms（降低 74.3%）**；消费端落库速率由单线程 ~25 单/秒提升至 **190.1 单/秒（~7x）**，5,000 有效单 26.3 秒全量落库零失败；在 20:1 合理高竞争下达 **6,412.3 QPS（P99 96 ms，0 错误）**。

### 1-C 账实一致性核对（20,000 请求抢 1,000 库存）

压测结束并等待 RabbitMQ 消费者排空后，直接查询 MySQL 权威表核对：

| 核对项 | 查询来源 | 预期值 | 实测值 | 结论 |
|---|---|---:|---:|---|
| 最终落库订单数 | `SELECT COUNT(*) FROM sport_order WHERE seckill_id=?` | 1,000 | **1,000** | 零超卖、零漏单 |
| 独立成交用户数 | `SELECT COUNT(DISTINCT user_id) FROM sport_order WHERE seckill_id=?` | 1,000 | **1,000** | 严格每人限购 1 件 |
| 活动表剩余库存 | `SELECT available_stock FROM seckill_product WHERE id=?` | 0 | **0** | 库存精准归零 |
| 台账成功终态数 | `SELECT COUNT(*) FROM purchase_request WHERE target_id=? AND state='READY'` | 1,000 | **1,000** | 回执与订单一致 |
| 台账失败记录数 | `SELECT COUNT(*) FROM purchase_request WHERE target_id=? AND state='FAILED'` | 0 | **0** | 零异常掉单 |

---

## 2. 积分赛季总分表与 Redis 榜单压测（20 万流水 / 1 万用户规模）

构造独立测试赛季（`season_id = 99`）：`10,000` 个独立用户（同步写入 `yd_user`）、`200,000` 条 `sport_points_record` 积分流水（含打卡加分、签到及 20% 用户负向冲正）及对应 `10,000` 行 `user_season_points` 赛季总分表。

### 2-A. MySQL 建榜与 Redis 降级查询耗时对照（`EXPLAIN ANALYZE` 5 次中位数）

| 查询场景 | 聚合 20 万明细流水（Before） | 走赛季总分表索引（After） | 加速比 |
|---|---:|---:|---:|
| **Redis 降级分页查榜（第 1 页 Top 20）** | **1,005.00 ms**（临时表聚合 + Sort） | **0.03 ms**（`idx_season_rank` 覆盖索引） | **~33,500x** |
| **Redis 降级深度分页（第 50 页）** | **994.00 ms**（临时表聚合 + Sort） | **0.36 ms**（`idx_season_rank` 覆盖索引） | **~2,760x** |
| **全量建榜扫描（10,000 上榜用户）** | **931.00 ms**（临时表全聚合） | **5.09 ms**（主键 `(season_id, user_id)` 顺序扫） | **~183x** |

### 2-B. Redis ZSet 实时榜单稳态压测（10,000 上榜用户，30 秒稳态）

压测接口 `GET :8083/boards/total?seasonId=99&pageNo={p}&pageSize=20`（携带随机测试 `X-User-Id` 真实计算 `myRank`；流量按 **80% 前 5 页热榜 + 20% 第 6~50 页随机翻页**分布，统计时剔除前 3 秒预热期）：

| 压测并发 | 稳态请求数 | 实测吞吐 (QPS) | 平均耗时 | P50 | P95 | P99 | Max | 错误率 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **100 并发（30s 稳态）** | 132,737 | **4,966.8** | 20.0 ms | 18 ms | 34 ms | **50 ms** | 160 ms | **0.00%** |
| **200 并发（30s 稳态）** | 143,576 | **5,412.2** | 36.8 ms | 36 ms | 47 ms | **55 ms** | 89 ms | **0.00%** |

---

## 3. 真实中间件并发正确性与故障注入测试

针对 `PurchaseLedger` 与 5 份 Redis Lua 脚本执行连接真实本地 MySQL + Redis + RabbitMQ 的并发集成测试（`PurchaseLedgerConcurrencyTest`、`PurchaseLuaScriptTest`）：

| 测试用例 | 覆盖场景与注入条件 | 验证结果 |
|---|---|---|
| **60 用户抢 20 库存 + 3 并发库存重建交错** | 初始库存 20 件，60 个不同用户线程 `CountDownLatch` 同步抢购，同时穿插 3 个并发线程反复执行 `rebuildInventory` | **PASS** — 恰好 20 人成功、40 人售罄，DB 与 Redis 最终余量均为 0，验证并发重建绝不丢失排队预扣 |
| **售罄挡板下的幂等重试与防篡改** | 库存归零并置本地 2 秒首次售罄时间戳挡板后，已中单用户携原有效 `pt1.*` 防伪令牌重试；同 `requestId` 更换活动/数量重放 | **PASS** — 验签通过且落在售罄时间窗内的原参数请求仅查 Redis 幂等键（0 DB）复用原订单号；未签名/超时/篡改参数精准拦截（`409 CONFLICT` / 售罄挡板） |
| **崩溃窗口僵尸在途预扣自愈** | 模拟 Redis 预扣成功但未发 MQ 宕机，超时 2 分钟后执行 `PurchaseLedger.repairs()` | **PASS** — `purchase_sweep_pending.lua` 自动扫出标 `FAILED + dirty=1`，经 `inventory_replace.lua` 按库绝对值回补库存与限购名额 |
| **5 份 Lua 脚本边界返回码全覆盖** | 覆盖 `purchase_reserve / inventory_replace / purchase_complete / purchase_fail_receipt / purchase_sweep_pending` 全部返回码 | **PASS** — 全部集成测试通过（0 失败） |

---

## 4. 本地复现命令

```powershell
# 1. 启动业务服务（标准 JVM 参数，避免开发限核影响压测）
java -Xms512m -Xmx1024m -XX:+UseG1GC "-Dfile.encoding=UTF-8" -jar yuedong-user/target/yuedong-user-1.0.0.jar
java -Xms512m -Xmx1024m -XX:+UseG1GC "-Dfile.encoding=UTF-8" -jar yuedong-points/target/yuedong-points-1.0.0.jar
java -Xms512m -Xmx1024m -XX:+UseG1GC "-Dfile.encoding=UTF-8" -jar yuedong-product/target/yuedong-product-1.0.0.jar

# 2. 运行真实中间件并发正确性集成测试（执行前需先停止独立的 yuedong-product 进程避免抢队列）
$env:YD_INTEGRATION='true'; $env:YD_REDIS_INTEGRATION='true'
mvn -pl yuedong-product -am test "-Dtest=PurchaseLedgerConcurrencyTest,PurchaseLuaScriptTest" "-Dsurefire.failIfNoSpecifiedTests=false"

# 3. 运行 AI 教练全套单测、无状态并发压测与评测（详见 docs/eval-report.md）
cd agent
uv run --extra ops pytest -q
uv run python scripts/bench_stateless_concurrency.py
uv run python -m evals.run_eval --rag --routing          # 280 题离线 RAG + 工具延迟加载（加 --include-api 含百炼混合精排）
uv run python -m evals.run_eval --live                   # 真实 DeepSeek 端到端评测
```
