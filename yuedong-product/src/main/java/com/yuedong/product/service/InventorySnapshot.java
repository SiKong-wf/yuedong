package com.yuedong.product.service;

import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;

/**
 * 并发安全的库存与用户限购快照替换器。
 *
 * <p>在 Redis 单线程 Lua 内原子剔除已落库/终态的 pending 项，保留并叠加并发进入的在途预扣，
 * 再整体覆盖 stock 与 counts，避免重建与高并发热路径预扣互相覆盖。</p>
 */
final class InventorySnapshot {
    private static final RedisScript<Long> REPLACE =
            RedisScript.of(new ClassPathResource("lua/inventory_replace.lua"), Long.class);

    private InventorySnapshot() {}

    static int replace(StringRedisTemplate redis,
                       String stockKey,
                       String countsKey,
                       String pendingKey,
                       String activePendingKey,
                       String targetMember,
                       int dbAvailable,
                       Map<Long, Integer> dbUsers,
                       Collection<Long> settledOrderIds,
                       Duration ttl) {
        List<String> args = new ArrayList<>();
        args.add(Long.toString(Math.max(1, ttl.toMillis())));
        args.add(Integer.toString(Math.max(0, dbAvailable)));
        args.add(targetMember);
        int settledCount = settledOrderIds == null ? 0 : settledOrderIds.size();
        args.add(Integer.toString(settledCount));
        if (settledOrderIds != null) {
            for (Long id : settledOrderIds) {
                args.add(id.toString());
            }
        }
        if (dbUsers != null) {
            dbUsers.forEach((uid, qty) -> {
                if (uid != null && qty != null && qty > 0) {
                    args.add(uid.toString());
                    args.add(qty.toString());
                }
            });
        }
        Long result = redis.execute(
                REPLACE,
                List.of(stockKey, countsKey, pendingKey, activePendingKey),
                args.toArray());
        return result == null ? Math.max(0, dbAvailable) : result.intValue();
    }
}
