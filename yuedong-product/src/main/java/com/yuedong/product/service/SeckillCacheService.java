/*
 * 职责：秒杀两级活动元信息缓存与 Redis 活跃索引/空值占位/库存快照管理，以及本机售罄挡板。
 * 所属层：service（缓存组件）
 * 被谁调用：SeckillService、OrderService（取消单清理本机售罄挡板）
 * 依赖：StringRedisTemplate、ObjectMapper、InventorySnapshot（inventory_replace.lua）、PurchaseLedger
 */
package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.connection.StringRedisConnection;
import org.springframework.data.redis.core.RedisCallback;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.Clock;
import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Slf4j
@Service
public class SeckillCacheService {

    public static final String INFO_KEY_PREFIX = "yuedong:seckill:info:";
    public static final String INFO_NULL_KEY_PREFIX = "yuedong:seckill:info:null:";
    public static final String STOCK_KEY_PREFIX = "yuedong:seckill:stock:";
    public static final String BOUGHT_KEY_PREFIX = "yuedong:seckill:bought:";
    public static final String ACTIVE_IDS_KEY = "yuedong:seckill:active:ids";
    public static final String ACTIVE_EMPTY_KEY = "yuedong:seckill:active:empty";

    private static final Duration NULL_INFO_TTL = Duration.ofSeconds(60);
    private static final Duration ACTIVE_EMPTY_TTL = Duration.ofSeconds(30);

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final Clock clock;
    /** 本机售罄挡板（记录首次观测售罄的毫秒时间戳，Caffeine 限容并带 2 秒兜底过期，防止残留永久脏标记）。 */
    private final Cache<Long, Long> soldOutCache = Caffeine.newBuilder()
            .maximumSize(1_000)
            .expireAfterWrite(Duration.ofSeconds(2))
            .build();
    /** 活动只读元信息本地缓存（TTL 5 秒，前置在 Redis 之前，省去高频 JSON 反序列化）。 */
    private final Cache<Long, SeckillInfoCache> localInfoCache = Caffeine.newBuilder()
            .maximumSize(500)
            .expireAfterWrite(Duration.ofSeconds(5))
            .build();

    @Autowired
    public SeckillCacheService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper) {
        this(redisTemplate, objectMapper, Clock.systemUTC());
    }

    SeckillCacheService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper, Clock clock) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
        this.clock = clock == null ? Clock.systemUTC() : clock;
    }

    /**
     * 预热活动信息与秒杀库存到 Redis，加入活跃索引，并清除旧售罄与空值标记。
     */
    public void reheat(SeckillInfoCache info, int availableStock, Map<Long, Integer> boughtMap, Duration ttl) {
        reheat(info, availableStock, boughtMap, Set.of(), ttl);
    }

    /**
     * 并发安全地校准/预热秒杀库存：在 Redis Lua 内剔除已终态订单并保留并发在途预扣。
     */
    public void reheat(SeckillInfoCache info, int availableStock, Map<Long, Integer> boughtMap,
                       Collection<Long> settledOrderIds, Duration ttl) {
        Duration effectiveTtl = normalizeTtl(ttl);
        int finalAvailable;
        try {
            redisTemplate.delete(List.of(nullInfoKey(info.getId()), ACTIVE_EMPTY_KEY));
            redisTemplate.opsForValue().set(
                    infoKey(info.getId()), objectMapper.writeValueAsString(info), effectiveTtl);
            finalAvailable = InventorySnapshot.replace(
                    redisTemplate,
                    stockKey(info.getId()),
                    boughtKey(info.getId()),
                    PurchaseLedger.pendingKey(PurchaseLedger.SALE, info.getId()),
                    PurchaseLedger.ACTIVE_PENDING_KEY,
                    PurchaseLedger.targetMember(PurchaseLedger.SALE, info.getId()),
                    availableStock,
                    boughtMap,
                    settledOrderIds,
                    effectiveTtl);
            addActiveId(info.getId(), info.getStartTime());
            localInfoCache.put(info.getId(), info);
        } catch (Exception e) {
            throw new IllegalStateException("秒杀活动预热 Redis 失败", e);
        }
        updateLocalSoldOut(info.getId(), finalAvailable);
    }


    /**
     * 下线或删除活动缓存并移出活跃列表。
     */
    public void evictActivity(Long seckillId) {
        soldOutCache.invalidate(seckillId);
        localInfoCache.invalidate(seckillId);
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
        localInfoCache.put(info.getId(), info);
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
        localInfoCache.invalidate(seckillId);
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
     * 批量读取活动元信息缓存（先查本地 Caffeine，未命中再批量读 Redis）。
     */
    public Map<Long, SeckillInfoCache> readInfosBatch(List<Long> ids) {
        Map<Long, SeckillInfoCache> map = new HashMap<>();
        if (ids == null || ids.isEmpty()) {
            return map;
        }
        List<Long> missingIds = new ArrayList<>();
        for (Long id : ids) {
            if (id == null) {
                continue;
            }
            SeckillInfoCache local = localInfoCache.getIfPresent(id);
            if (local != null) {
                map.put(id, local);
            } else if (!missingIds.contains(id)) {
                missingIds.add(id);
            }
        }
        if (missingIds.isEmpty()) {
            return map;
        }
        try {
            List<String> keys = missingIds.stream().map(this::infoKey).toList();
            List<String> values = redisTemplate.opsForValue().multiGet(keys);
            if (values == null) {
                return map;
            }
            for (int i = 0; i < missingIds.size() && i < values.size(); i++) {
                String json = values.get(i);
                if (StringUtils.hasText(json)) {
                    try {
                        SeckillInfoCache info = objectMapper.readValue(json, SeckillInfoCache.class);
                        Long id = missingIds.get(i);
                        localInfoCache.put(id, info);
                        map.put(id, info);
                    } catch (Exception parseEx) {
                        log.warn("解析秒杀信息缓存失败，seckillId={}", missingIds.get(i), parseEx);
                    }
                }
            }
        } catch (Exception e) {
            log.warn("批量读取秒杀活动信息缓存失败", e);
        }
        return map;
    }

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
     * 读取活动元信息缓存（先查本地 Caffeine，未命中再查 Redis）；不存在或损坏时返回 null 由调用方回源 DB。
     */
    public SeckillInfoCache readInfo(Long seckillId) {
        if (seckillId == null) {
            return null;
        }
        SeckillInfoCache local = localInfoCache.getIfPresent(seckillId);
        if (local != null) {
            return local;
        }
        try {
            String json = redisTemplate.opsForValue().get(infoKey(seckillId));
            if (json == null) {
                return null;
            }
            SeckillInfoCache info = objectMapper.readValue(json, SeckillInfoCache.class);
            localInfoCache.put(seckillId, info);
            return info;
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

    /**
     * 批量读取某用户在多场秒杀活动中的已购件数（多活动走单次 Pipeline 消除 N+1 往返）。
     */
    public Map<Long, Integer> readUserBoughtBatch(List<Long> seckillIds, Long userId) {
        Map<Long, Integer> map = new HashMap<>();
        if (userId == null || seckillIds == null || seckillIds.isEmpty()) {
            return map;
        }
        if (seckillIds.size() == 1) {
            Long id = seckillIds.get(0);
            if (id != null) {
                map.put(id, readUserBought(id, userId));
            }
            return map;
        }
        String uid = String.valueOf(userId);
        try {
            List<Object> results = redisTemplate.executePipelined((RedisCallback<Object>) connection -> {
                StringRedisConnection strConn = (StringRedisConnection) connection;
                for (Long id : seckillIds) {
                    if (id != null) {
                        strConn.hGet(boughtKey(id), uid);
                    }
                }
                return null;
            });
            List<Long> nonNullIds = seckillIds.stream().filter(id -> id != null).toList();
            if (results != null && results.size() == nonNullIds.size()) {
                for (int i = 0; i < nonNullIds.size(); i++) {
                    Object val = results.get(i);
                    int qty = val == null ? 0 : Integer.parseInt(String.valueOf(val));
                    map.put(nonNullIds.get(i), qty);
                }
                return map;
            }
        } catch (Exception e) {
            log.warn("Pipeline 批量读取秒杀用户已购数量失败，降级逐条查询，userId={}", userId, e);
        }
        for (Long id : seckillIds) {
            if (id != null) {
                map.put(id, readUserBought(id, userId));
            }
        }
        return map;
    }

    public boolean isLocalSoldOut(Long seckillId) {
        return getLocalSoldOutAt(seckillId) != null;
    }

    /** 返回本机售罄挡板记录的首次售罄毫秒时间戳；未售罄或已过期返回 null。 */
    public Long getLocalSoldOutAt(Long seckillId) {
        return seckillId == null ? null : soldOutCache.getIfPresent(seckillId);
    }

    public void clearLocalSoldOut(Long seckillId) {
        if (seckillId != null) {
            soldOutCache.invalidate(seckillId);
        }
    }

    /** 记录本机售罄时间戳（窗口内保留最早观测到的售罄时刻，防止并发重复标记把放行时间窗向后推）。 */
    public void markLocalSoldOut(Long seckillId) {
        if (seckillId != null) {
            soldOutCache.asMap().putIfAbsent(seckillId, clock.millis());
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
            markLocalSoldOut(seckillId);
        } else {
            clearLocalSoldOut(seckillId);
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

    String stockKey(Long seckillId) {
        return STOCK_KEY_PREFIX + seckillId;
    }

    String boughtKey(Long seckillId) {
        return BOUGHT_KEY_PREFIX + seckillId;
    }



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
}
