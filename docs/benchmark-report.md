# 悦动（Yuedong）性能压测与并发正确性报告

- **压测日期**：`2026-12-16`
- **压测工具**：Apache JMeter `5.6.3`（Non-GUI 模式，HTTP/1.1 Keep-Alive）
- **测试环境**：Windows 11 本机全栈单机（16 逻辑核 / 13.7 GB 内存）、JDK 17、MySQL 8.0（4 库 19 表）、Redis 7、RabbitMQ 3.x
- **被测服务 JVM 参数**：`yuedong-product` 以 `-Xms512m -Xmx1024m -XX:+UseG1GC` 运行（热路径零 MySQL 事务、单次 Redis Lua RTT）

---

## 1. JMeter 5.6.3 核心接口压测结果

| 压测场景 | 目标接口 | 并发与请求量 | 实测吞吐 (QPS) | 平均耗时 | P50 | P95 | P99 | 错误率 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| **新版纯 Redis 秒杀热路径** | `POST /seckill/{id}/order` | 500 并发 / 20,000 独立用户 / 200,000 请求抢 1,000 库存（3s 平滑建连） | **19,000.6** | 21.9 ms | 18 ms | **35 ms** | **113 ms** | **0.0%** |
| **商品分类列表多级缓存** | `GET /products/page?categoryId=1&pageNo=1&pageSize=10` | 500 并发 / 20,000 请求（3s 平滑建连） | **7,246.4** | **1.7 ms** | 1 ms | 7 ms | **13 ms** | **0.0%** |
| **赛季总榜（标准 JVM）** | `GET /boards/total?pageNo=1&pageSize=20` | 500 并发 / 20,000 请求 | **5,259.0** | — | — | — | **114 ms** | **0.0%** |

> 注：本次复测时 `yuedong-points` 为 2 核低配开发参数启动（`-XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1`），同条件 500 并发 20,000 请求 0 错误率实测 2,520.8 QPS；标准 JVM 下为 5,259 QPS（P99 114ms）。

### 秒杀压测账实一致性核对（200,000 请求抢 1,000 库存）

JMeter 200,000 次请求结束后，等待 RabbitMQ 异步消费者排空队列，直接查询 MySQL 权威表核对：

| 核对项 | 查询语句 / 来源 | 预期值 | 实测值 | 结论 |
|---|---|---:|---:|---|
| 最终落库订单数 | `SELECT COUNT(*) FROM sport_order WHERE seckill_id=?` | 1,000 | **1,000** | 零超卖、零漏单 |
| 独立成交用户数 | `SELECT COUNT(DISTINCT user_id) FROM sport_order WHERE seckill_id=?` | 1,000 | **1,000** | 严格每人限购 1 件 |
| 活动表剩余库存 | `SELECT available_stock FROM seckill_product WHERE id=?` | 0 | **0** | 库存精准归零 |
| 台账成功终态数 | `SELECT COUNT(*) FROM purchase_request WHERE target_id=? AND state='READY'` | 1,000 | **1,000** | 回执与订单完全一致 |
| 台账失败记录数 | `SELECT COUNT(*) FROM purchase_request WHERE target_id=? AND state='FAILED'` | 0 | **0** | 零异常掉单 |

---

## 2. 真实中间件并发正确性与故障注入测试

除 JMeter 吞吐压测外，针对重构后的 `PurchaseLedger` + 5 份 Lua 脚本执行了连接真实本地 MySQL + Redis 的并发集成测试（`PurchaseLedgerConcurrencyTest`、`PurchaseLuaScriptTest`）：

| 测试用例 | 覆盖场景与注入条件 | 验证结果 |
|---|---|---|
| **60 并发抢购 + 3 并发库存重建交错** | 初始库存 10 件，60 个不同用户线程 `CountDownLatch` 同步抢购，同时穿插 3 个并发线程反复执行 `rebuildInventory` | **PASS** — 恰好 10 人成功、50 人售罄，DB 与 Redis 最终余量均为 0，验证并发重建绝不丢失在途预扣 |
| **售罄挡板下的幂等重试与防篡改** | 库存归零并置本地 2 秒售罄挡板后，已中单用户携原 `requestId` 重试；同 `requestId` 更换活动/数量重放 | **PASS** — 原参数仅查 Redis 幂等键（0 DB）复用原订单号；篡改参数精准拦截 `409 CONFLICT` |
| **崩溃窗口僵尸在途预扣自愈** | 模拟 Redis 预扣成功但未发 MQ 宕机，超时 2 分钟后执行 `PurchaseLedger.repairs()` | **PASS** — `purchase_sweep_pending.lua` 自动扫出标 `FAILED + dirty=1`，经 `inventory_replace.lua` 按库绝对值回补库存与限购名额 |
| **5 份 Lua 脚本边界返回码全覆盖** | 覆盖 `purchase_reserve / inventory_replace / purchase_complete / purchase_fail_receipt / purchase_sweep_pending` 全部返回码 | **PASS** — 5/5 集成测试 + 96/96 单元测试全部通过（0 失败） |

---

## 3. 本地复现命令

```powershell
# 1. 启动商品服务（标准 JVM 参数，避免开发限核影响压测）
java -Xms512m -Xmx1024m -XX:+UseG1GC "-Dfile.encoding=UTF-8" -jar yuedong-product/target/yuedong-product-1.0.0.jar

# 2. 运行真实中间件并发正确性集成测试
$env:YD_INTEGRATION='true'; $env:YD_REDIS_INTEGRATION='true'
mvn -pl yuedong-product -am test "-Dtest=PurchaseLedgerConcurrencyTest,PurchaseLuaScriptTest" "-Dsurefire.failIfNoSpecifiedTests=false"

# 3. 运行 AI 教练全套单测与真机 Eval（详见 docs/eval-report.md）
cd agent
uv run pytest -q
uv run python -m evals.run_eval --live
```
