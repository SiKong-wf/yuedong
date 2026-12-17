package com.yuedong.product.service;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 真实 Redis 引擎下的 Lua 脚本集成测试（零 MySQL 依赖，隔离键前缀并在结束后清理）。
 */
@SpringBootTest(properties = {
        "spring.cloud.nacos.discovery.enabled=false",
        "spring.rabbitmq.listener.simple.auto-startup=false"
})
@EnabledIfEnvironmentVariable(named = "YD_REDIS_INTEGRATION", matches = "true")
class PurchaseLuaScriptTest {

    private static final RedisScript<String> RESERVE =
            RedisScript.of(new ClassPathResource("lua/purchase_reserve.lua"), String.class);
    private static final RedisScript<Long> COMPLETE =
            RedisScript.of(new ClassPathResource("lua/purchase_complete.lua"), Long.class);
    private static final RedisScript<Long> FAIL_RECEIPT =
            RedisScript.of(new ClassPathResource("lua/purchase_fail_receipt.lua"), Long.class);
    private static final RedisScript<String> SWEEP =
            RedisScript.of(new ClassPathResource("lua/purchase_sweep_pending.lua"), String.class);

    @Autowired
    private StringRedisTemplate redis;

    private final String prefix = "yuedong:test:lua:" + UUID.randomUUID() + ":";
    private final String stockKey = prefix + "stock";
    private final String countsKey = prefix + "counts";
    private final String pendingKey = prefix + "pending";
    private final String activeKey = prefix + "active";
    private final String receipt1 = prefix + "receipt:1";
    private final String receipt2 = prefix + "receipt:2";
    private final String receipt3 = prefix + "receipt:3";
    private final String idem1 = prefix + "idem:1";
    private final String idem2 = prefix + "idem:2";

    @AfterEach
    void cleanup() {
        redis.delete(List.of(stockKey, countsKey, pendingKey, activeKey, receipt1, receipt2, receipt3, idem1, idem2));
    }

    @Test
    void reserveCompleteFailReplaceAndSweepShouldBeExactOnRealRedis() {
        String member = "SALE:999";

        // 1. 缓存缺失返回 -4
        assertEquals("-4:", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt1, idem1),
                "SALE", "999", "101", "1", "2", "1001", "req-1", "5000"));

        // 2. 初始化库存=2
        int initStock = InventorySnapshot.replace(
                redis, stockKey, countsKey, pendingKey, activeKey, member,
                2, Map.of(), List.of(), Duration.ofMinutes(10));
        assertEquals(2, initStock);
        assertEquals("2", redis.opsForValue().get(stockKey));

        // 3. qty=3 > stock=2 返回 -5，且不占用 idem1
        assertEquals("-5:", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt1, idem1),
                "SALE", "999", "101", "3", "5", "1001", "req-1", "5000"));
        assertNull(redis.opsForValue().get(idem1));

        // 4. 正常预扣 qty=1 -> 1:1001，stock 变为 1，pending/receipt/idem 同步写入
        assertEquals("1:1001", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt1, idem1),
                "SALE", "999", "101", "1", "2", "1001", "req-1", "5000"));
        assertEquals("1", redis.opsForValue().get(stockKey));
        assertEquals("1", redis.opsForHash().get(countsKey, "101"));
        assertEquals("101:1:5000", redis.opsForHash().get(pendingKey, "1001"));
        assertTrue(Boolean.TRUE.equals(redis.opsForSet().isMember(activeKey, member)));
        assertEquals("QUEUING", redis.opsForHash().get(receipt1, "state"));
        assertTrue(redis.getExpire(countsKey) > 0);

        // 5. 同请求号重试幂等命中 -> 2:1001，库存不二次扣减；更换数量返回 -6
        assertEquals("2:1001", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt2, idem1),
                "SALE", "999", "101", "1", "2", "1002", "req-1", "6000"));
        assertEquals("-6:", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt2, idem1),
                "SALE", "999", "101", "2", "2", "1002", "req-1", "6000"));
        assertEquals("1", redis.opsForValue().get(stockKey));

        // 6. 第二位用户抢最后一件 -> 1:1002，stock 归零；第三人抢购返回 -1
        assertEquals("1:1002", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt2, idem2),
                "SALE", "999", "102", "1", "1", "1002", "req-2", "9000"));
        assertEquals("-1:", redis.execute(RESERVE,
                List.of(stockKey, countsKey, pendingKey, activeKey, receipt3),
                "SALE", "999", "103", "1", "1", "1003", "req-3", "9500"));

        // 7. 并发安全重建：假设 1001 已落库（dbAvailable=1, dbUsers={101:1}, settled=[1001]），1002 仍在途
        int rebuiltStock = InventorySnapshot.replace(
                redis, stockKey, countsKey, pendingKey, activeKey, member,
                1, Map.of(101L, 1), List.of(1001L), Duration.ofMinutes(10));
        assertEquals(0, rebuiltStock);
        assertEquals("0", redis.opsForValue().get(stockKey));
        assertEquals("1", redis.opsForHash().get(countsKey, "101"));
        assertEquals("1", redis.opsForHash().get(countsKey, "102"));
        assertNull(redis.opsForHash().get(pendingKey, "1001"));
        assertEquals("102:1:9000", redis.opsForHash().get(pendingKey, "1002"));

        // 8. 超时扫描：cutoff=8000 时 1002(ts=9000) 不超时；cutoff=10000 时命中 1002
        assertEquals("", redis.execute(SWEEP, List.of(pendingKey, activeKey), member, "8000", "200"));
        assertEquals("1002:102:1:9000", redis.execute(SWEEP, List.of(pendingKey, activeKey), member, "10000", "200"));

        // 9. 完成 1001（READY）后迟到的 fail 不得覆盖 READY；对仍在 QUEUING 的 1002 可标记 FAILED
        redis.execute(COMPLETE, List.of(pendingKey, activeKey, receipt1), "1001", member, "86400000");
        assertEquals("READY", redis.opsForHash().get(receipt1, "state"));
        assertEquals(0L, redis.execute(FAIL_RECEIPT, List.of(receipt1), "late fail", "86400000"));
        assertEquals("READY", redis.opsForHash().get(receipt1, "state"));

        assertEquals(1L, redis.execute(FAIL_RECEIPT, List.of(receipt2), "timeout", "86400000"));
        assertEquals("FAILED", redis.opsForHash().get(receipt2, "state"));
        assertEquals("timeout", redis.opsForHash().get(receipt2, "reason"));

        // 10. 1002 失败后再次重建（settled=[1002]），释放 1002 的 1 件库存并清空 activeKey
        int restoredStock = InventorySnapshot.replace(
                redis, stockKey, countsKey, pendingKey, activeKey, member,
                1, Map.of(101L, 1), List.of(1002L), Duration.ofMinutes(10));
        assertEquals(1, restoredStock);
        assertEquals("1", redis.opsForValue().get(stockKey));
        assertNull(redis.opsForHash().get(countsKey, "102"));
        assertFalse(Boolean.TRUE.equals(redis.opsForSet().isMember(activeKey, member)));
    }
}
