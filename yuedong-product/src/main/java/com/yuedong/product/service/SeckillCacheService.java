/*
 * 职责：秒杀 Redis 缓存与 Lua 原子预扣/补偿组件，并维护活跃列表缓存、穿透空值占位、MQ 上下文、失败标记与本机售罄挡板。
 * 所属层：service（缓存与并发控制组件）
 * 被谁调用：SeckillService、SeckillOrderConsumer、OrderService、RabbitConfig
 * 依赖：StringRedisTemplate、ObjectMapper、lua/seckill_deduct.lua、lua/seckill_rollback.lua
 */
package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 秒杀缓存与原子库存服务。
 */
@Slf4j
@Service
public class SeckillCacheService {

    public static final String INFO_KEY_PREFIX = "yuedong:seckill:info:";
    public static final String INFO_NULL_KEY_PREFIX = "yuedong:seckill:info:null:";
    public static final String STOCK_KEY_PREFIX = "yuedong:seckill:stock:";
    public static final String BOUGHT_KEY_PREFIX = "yuedong:seckill:bought:";
    public static final String ACTIVE_IDS_KEY = "yuedong:seckill:active:ids";
    public static final String ACTIVE_EMPTY_KEY = "yuedong:seckill:active:empty";
    public static final String ORDER_FAIL_KEY_PREFIX = "yuedong:seckill:order:fail:";
    public static final String MQ_PENDING_KEY_PREFIX = "yuedong:seckill:mq:pending:";

    private static final Duration NULL_INFO_TTL = Duration.ofSeconds(60);
    private static final Duration ACTIVE_EMPTY_TTL = Duration.ofSeconds(30);
    private static final Duration ORDER_FAIL_TTL = Duration.ofMinutes(10);
    private static final Duration MQ_PENDING_TTL = Duration.ofMinutes(5);

    private static final RedisScript<Long> DEDUCT_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/seckill_deduct.lua"), Long.class);
    private static final RedisScript<Long> ROLLBACK_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/seckill_rollback.lua"), Long.class);

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final ConcurrentHashMap<Long, Boolean> soldOutMap = new ConcurrentHashMap<>();

    public SeckillCacheService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
    }

    /**
     * 预热活动信息与秒杀库存到 Redis，加入活跃索引，并清除旧售罄与空值标记。
     */
    public void preheat(SeckillInfoCache info, int availableStock, Duration ttl) {
        Duration effectiveTtl = normalizeTtl(ttl);
        try {
            redisTemplate.delete(List.of(nullInfoKey(info.getId()), ACTIVE_EMPTY_KEY));
            redisTemplate.opsForValue().set(
                    infoKey(info.getId()), objectMapper.writeValueAsString(info), effectiveTtl);
            redisTemplate.opsForValue().set(
                    stockKey(info.getId()), String.valueOf(Math.max(availableStock, 0)), effectiveTtl);
            redisTemplate.expire(boughtKey(info.getId()), effectiveTtl);
            addActiveId(info.getId(), info.getStartTime());
        } catch (Exception e) {
            throw new IllegalStateException("秒杀活动预热 Redis 失败", e);
        }
        updateLocalSoldOut(info.getId(), availableStock);
    }

    /**
     * 校准预热：在预热信息与库存基础上，用数据库真实有效购买汇总重建用户已购 Hash。
     */
    public void reheat(SeckillInfoCache info, int availableStock, Map<Long, Integer> boughtMap, Duration ttl) {
        preheat(info, availableStock, ttl);
        Duration effectiveTtl = normalizeTtl(ttl);
        String bKey = boughtKey(info.getId());
        try {
            redisTemplate.delete(bKey);
            if (boughtMap != null && !boughtMap.isEmpty()) {
                Map<String, String> hashValues = new HashMap<>(boughtMap.size());
                boughtMap.forEach((uid, qty) -> {
                    if (uid != null && qty != null && qty > 0) {
                        hashValues.put(String.valueOf(uid), String.valueOf(qty));
                    }
                });
                if (!hashValues.isEmpty()) {
                    redisTemplate.opsForHash().putAll(bKey, hashValues);
                    redisTemplate.expire(bKey, effectiveTtl);
                }
            }
        } catch (Exception e) {
            throw new IllegalStateException("校准重建秒杀已购记录失败", e);
        }
    }

    /**
     * 下线或删除活动缓存并移出活跃列表。
     */
    public void evictActivity(Long seckillId) {
        soldOutMap.remove(seckillId);
        removeFromActiveIds(seckillId);
        try {
            redisTemplate.delete(List.of(infoKey(seckillId), stockKey(seckillId), nullInfoKey(seckillId)));
        } catch (Exception e) {
            log.warn("清理秒杀活动缓存失败，seckillId={}", seckillId, e);
        }
    }

    /**
     * 缓存单个活动元信息（不覆盖库存 key）。
     */
    public void cacheInfo(SeckillInfoCache info, Duration ttl) {
        if (info == null || info.getId() == null) {
            return;
        }
        try {
            redisTemplate.delete(nullInfoKey(info.getId()));
            redisTemplate.opsForValue().set(
                    infoKey(info.getId()), objectMapper.writeValueAsString(info), normalizeTtl(ttl));
        } catch (Exception e) {
            log.warn("回写秒杀活动信息缓存失败，seckillId={}", info.getId(), e);
        }
    }

    public boolean isNullInfoCached(Long seckillId) {
        try {
            return Boolean.TRUE.equals(redisTemplate.hasKey(nullInfoKey(seckillId)));
        } catch (Exception e) {
            return false;
        }
    }

    public void cacheNullInfo(Long seckillId) {
        try {
            redisTemplate.opsForValue().set(nullInfoKey(seckillId), "1", NULL_INFO_TTL);
        } catch (Exception e) {
            log.warn("写入秒杀空值占位失败，seckillId={}", seckillId, e);
        }
    }

    /**
     * 读取 Redis 中的活跃秒杀活动 ID 列表；Redis 异常返回 null 由调用方降级 DB。
     */
    public List<Long> readActiveIds() {
        try {
            ZSetOperations<String, String> zSet = redisTemplate.opsForZSet();
            if (zSet == null) {
                return List.of();
            }
            Set<String> members = zSet.range(ACTIVE_IDS_KEY, 0, -1);
            if (members == null || members.isEmpty()) {
                return List.of();
            }
            List<Long> ids = new ArrayList<>(members.size());
            for (String m : members) {
                if (StringUtils.hasText(m)) {
                    ids.add(Long.valueOf(m));
                }
            }
            return ids;
        } catch (Exception e) {
            log.warn("读取活跃秒杀列表索引失败", e);
            return null;
        }
    }

    public boolean isActiveEmptyCached() {
        try {
            return Boolean.TRUE.equals(redisTemplate.hasKey(ACTIVE_EMPTY_KEY));
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * 回源重建活跃活动索引与元信息缓存（绝不覆盖已有库存 key）。
     */
    public void replaceActiveCache(List<SeckillInfoCache> infos) {
        try {
            if (infos == null || infos.isEmpty()) {
                redisTemplate.delete(ACTIVE_IDS_KEY);
                redisTemplate.opsForValue().set(ACTIVE_EMPTY_KEY, "1", ACTIVE_EMPTY_TTL);
                return;
            }
            redisTemplate.delete(ACTIVE_EMPTY_KEY);
            for (SeckillInfoCache info : infos) {
                Duration ttl = info.getEndTime() == null
                        ? Duration.ofDays(1)
                        : Duration.between(LocalDateTime.now(), info.getEndTime()).plusDays(1);
                cacheInfo(info, ttl);
                addActiveId(info.getId(), info.getStartTime());
            }
        } catch (Exception e) {
            log.warn("重建活跃秒杀列表缓存失败", e);
        }
    }

    public void removeFromActiveIds(Long seckillId) {
        if (seckillId == null) {
            return;
        }
        try {
            ZSetOperations<String, String> zSet = redisTemplate.opsForZSet();
            if (zSet != null) {
                zSet.remove(ACTIVE_IDS_KEY, String.valueOf(seckillId));
            }
        } catch (Exception e) {
            log.warn("从活跃列表移除秒杀活动失败，seckillId={}", seckillId, e);
        }
    }

    /**
     * 批量读取活动元信息缓存。
     */
    public Map<Long, SeckillInfoCache> readInfosBatch(List<Long> ids) {
        Map<Long, SeckillInfoCache> map = new HashMap<>();
        if (ids == null || ids.isEmpty()) {
            return map;
        }
        try {
            List<String> keys = ids.stream().map(this::infoKey).toList();
            List<String> values = redisTemplate.opsForValue().multiGet(keys);
            if (values == null) {
                return map;
            }
            for (int i = 0; i < ids.size() && i < values.size(); i++) {
                String json = values.get(i);
                if (StringUtils.hasText(json)) {
                    try {
                        map.put(ids.get(i), objectMapper.readValue(json, SeckillInfoCache.class));
                    } catch (Exception parseEx) {
                        log.warn("解析秒杀信息缓存失败，seckillId={}", ids.get(i), parseEx);
                    }
                }
            }
        } catch (Exception e) {
            log.warn("批量读取秒杀活动信息缓存失败", e);
        }
        return map;
    }

    /**
     * 批量读取实时库存缓存。
     */
    public Map<Long, Integer> readStocksBatch(List<Long> ids) {
        Map<Long, Integer> map = new HashMap<>();
        if (ids == null || ids.isEmpty()) {
            return map;
        }
        try {
            List<String> keys = ids.stream().map(this::stockKey).toList();
            List<String> values = redisTemplate.opsForValue().multiGet(keys);
            if (values == null) {
                return map;
            }
            for (int i = 0; i < ids.size() && i < values.size(); i++) {
                String val = values.get(i);
                if (StringUtils.hasText(val)) {
                    map.put(ids.get(i), Integer.valueOf(val));
                }
            }
        } catch (Exception e) {
            log.warn("批量读取秒杀库存缓存失败", e);
        }
        return map;
    }

    /**
     * 读取活动元信息缓存；不存在或损坏时返回 null 由调用方回源 DB。
     */
    public SeckillInfoCache readInfo(Long seckillId) {
        try {
            String json = redisTemplate.opsForValue().get(infoKey(seckillId));
            if (json == null) {
                return null;
            }
            return objectMapper.readValue(json, SeckillInfoCache.class);
        } catch (Exception e) {
            log.warn("读取秒杀活动信息缓存失败，seckillId={}", seckillId, e);
            return null;
        }
    }

    /**
     * 读取 Redis 中剩余库存，未预热或异常时返回 null。
     */
    public Integer readStock(Long seckillId) {
        try {
            String val = redisTemplate.opsForValue().get(stockKey(seckillId));
            return val == null ? null : Integer.valueOf(val);
        } catch (Exception e) {
            log.warn("读取秒杀库存缓存失败，seckillId={}", seckillId, e);
            return null;
        }
    }

    /**
     * 读取某用户在本场秒杀中已占位/已购件数。
     */
    public int readUserBought(Long seckillId, Long userId) {
        if (userId == null) {
            return 0;
        }
        try {
            Object val = redisTemplate.opsForHash().get(boughtKey(seckillId), String.valueOf(userId));
            return val == null ? 0 : Integer.parseInt(String.valueOf(val));
        } catch (Exception e) {
            log.warn("读取秒杀用户已购数量失败，seckillId={}, userId={}", seckillId, userId, e);
            return 0;
        }
    }

    public boolean isLocalSoldOut(Long seckillId) {
        return Boolean.TRUE.equals(soldOutMap.get(seckillId));
    }

    public void clearLocalSoldOut(Long seckillId) {
        soldOutMap.remove(seckillId);
    }

    /**
     * 执行秒杀 Lua 脚本原子校验限购并预扣库存。
     *
     * @return 1 成功 / -1 库存不足 / -2 超出限购 / -3 参数非法
     */
    public long deduct(Long seckillId, Long userId, int quantity, int perUserLimit) {
        Long res = redisTemplate.execute(
                DEDUCT_SCRIPT,
                List.of(stockKey(seckillId), boughtKey(seckillId)),
                String.valueOf(userId),
                String.valueOf(quantity),
                String.valueOf(perUserLimit));
        long code = res == null ? -1L : res;
        if (code == -1L) {
            soldOutMap.put(seckillId, Boolean.TRUE);
        }
        return code;
    }

    /**
     * 反向补偿：还回 Redis 秒杀库存并扣减用户已购计数，同时清理本机售罄挡板。
     */
    public void rollback(Long seckillId, Long userId, int quantity) {
        if (seckillId == null || userId == null || quantity <= 0) {
            return;
        }
        soldOutMap.remove(seckillId);
        try {
            redisTemplate.execute(
                    ROLLBACK_SCRIPT,
                    List.of(stockKey(seckillId), boughtKey(seckillId)),
                    String.valueOf(userId),
                    String.valueOf(quantity));
        } catch (Exception e) {
            log.warn("秒杀 Redis 库存补偿失败，seckillId={}, userId={}, qty={}",
                    seckillId, userId, quantity, e);
        }
    }

    /**
     * 暂存 MQ 发送确认上下文，用于在 Confirm ack=false 或 Return 时单次原子取出并回滚。
     */
    public void recordMqPending(Long orderId, Long seckillId, Long userId, int quantity) {
        if (orderId == null) {
            return;
        }
        try {
            String json = objectMapper.writeValueAsString(new MqPendingContext(seckillId, userId, quantity));
            redisTemplate.opsForValue().set(mqPendingKey(orderId), json, MQ_PENDING_TTL);
        } catch (Exception e) {
            log.warn("写入 MQ 确认上下文失败，orderId={}", orderId, e);
        }
    }

    /**
     * 原子消费 MQ 发送确认上下文，避免 Confirm 与 Return 同时触发重复回滚。
     */
    public MqPendingContext consumeMqPending(Long orderId) {
        if (orderId == null) {
            return null;
        }
        try {
            String json = redisTemplate.opsForValue().getAndDelete(mqPendingKey(orderId));
            if (!StringUtils.hasText(json)) {
                return null;
            }
            return objectMapper.readValue(json, MqPendingContext.class);
        } catch (Exception e) {
            log.warn("消费 MQ 确认上下文失败，orderId={}", orderId, e);
            return null;
        }
    }

    /**
     * 记录秒杀异步下单失败原因，让前端轮询在 1 秒内感知并停止等待。
     */
    public void markOrderFailed(Long orderId, String reason) {
        if (orderId == null) {
            return;
        }
        String text = StringUtils.hasText(reason) ? reason : "抢购失败，名额已释放";
        try {
            redisTemplate.opsForValue().set(orderFailKey(orderId), text, ORDER_FAIL_TTL);
        } catch (Exception e) {
            log.warn("写入秒杀失败状态标记失败，orderId={}", orderId, e);
        }
    }

    public String readOrderFailReason(Long orderId) {
        if (orderId == null) {
            return null;
        }
        try {
            return redisTemplate.opsForValue().get(orderFailKey(orderId));
        } catch (Exception e) {
            log.warn("读取秒杀失败状态标记失败，orderId={}", orderId, e);
            return null;
        }
    }

    private void addActiveId(Long seckillId, LocalDateTime startTime) {
        ZSetOperations<String, String> zSet = redisTemplate.opsForZSet();
        if (zSet == null) {
            return;
        }
        double score = startTime == null
                ? System.currentTimeMillis()
                : startTime.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli();
        zSet.add(ACTIVE_IDS_KEY, String.valueOf(seckillId), score);
    }

    private void updateLocalSoldOut(Long seckillId, int availableStock) {
        if (availableStock <= 0) {
            soldOutMap.put(seckillId, Boolean.TRUE);
        } else {
            soldOutMap.remove(seckillId);
        }
    }

    private Duration normalizeTtl(Duration ttl) {
        return ttl == null || ttl.isNegative() || ttl.isZero() ? Duration.ofHours(1) : ttl;
    }

    private String infoKey(Long seckillId) {
        return INFO_KEY_PREFIX + seckillId;
    }

    private String nullInfoKey(Long seckillId) {
        return INFO_NULL_KEY_PREFIX + seckillId;
    }

    private String stockKey(Long seckillId) {
        return STOCK_KEY_PREFIX + seckillId;
    }

    private String boughtKey(Long seckillId) {
        return BOUGHT_KEY_PREFIX + seckillId;
    }

    private String orderFailKey(Long orderId) {
        return ORDER_FAIL_KEY_PREFIX + orderId;
    }

    private String mqPendingKey(Long orderId) {
        return MQ_PENDING_KEY_PREFIX + orderId;
    }

    /**
     * 活动静态元信息缓存载体。
     */
    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class SeckillInfoCache {
        private Long id;
        private Long productId;
        private String productName;
        private String coverUrl;
        private Integer originalPrice;
        private Integer seckillPrice;
        private Integer totalStock;
        private Integer perUserLimit;
        private LocalDateTime startTime;
        private LocalDateTime endTime;
        private Integer status;
    }

    /**
     * MQ 发送确认回滚上下文。
     */
    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class MqPendingContext {
        private Long seckillId;
        private Long userId;
        private Integer quantity;
    }
}
