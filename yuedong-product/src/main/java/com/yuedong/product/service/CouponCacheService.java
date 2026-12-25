/*
 * 职责：优惠券两级元信息缓存与 Redis 活跃索引/空值占位/库存快照管理，以及本机售罄挡板与回源预热锁。
 * 所属层：service（缓存组件）
 * 被谁调用：CouponService
 * 依赖：StringRedisTemplate、ObjectMapper、InventorySnapshot（inventory_replace.lua）、PurchaseLedger
 */
package com.yuedong.product.service;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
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
public class CouponCacheService {

    public static final String INFO_KEY_PREFIX = "yuedong:coupon:info:";
    public static final String INFO_NULL_KEY_PREFIX = "yuedong:coupon:info:null:";
    public static final String STOCK_KEY_PREFIX = "yuedong:coupon:stock:";
    public static final String RECEIVED_KEY_PREFIX = "yuedong:coupon:received:";
    public static final String ACTIVE_IDS_KEY = "yuedong:coupon:active:ids";
    public static final String ACTIVE_EMPTY_KEY = "yuedong:coupon:active:empty";
    public static final String REHEAT_LOCK_KEY_PREFIX = "yuedong:lock:coupon:reheat:";

    private static final Duration NULL_INFO_TTL = Duration.ofSeconds(60);
    private static final Duration ACTIVE_EMPTY_TTL = Duration.ofSeconds(30);
    private static final Duration REHEAT_LOCK_TTL = Duration.ofSeconds(10);
    private static final Duration DEFAULT_LONG_TTL = Duration.ofDays(7);

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final Clock clock;
    /** 本机售罄挡板（记录首次观测售罄的毫秒时间戳，Caffeine 限容并带 2 秒兜底过期，防止残留永久脏标记）。 */
    private final Cache<Long, Long> soldOutCache = Caffeine.newBuilder()
            .maximumSize(1_000)
            .expireAfterWrite(Duration.ofSeconds(2))
            .build();
    /** 券模板只读元信息本地缓存（TTL 5 秒，前置在 Redis 之前，省去高频 JSON 反序列化）。 */
    private final Cache<Long, CouponInfoCache> localInfoCache = Caffeine.newBuilder()
            .maximumSize(500)
            .expireAfterWrite(Duration.ofSeconds(5))
            .build();

    @Autowired
    public CouponCacheService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper) {
        this(redisTemplate, objectMapper, Clock.systemUTC());
    }

    CouponCacheService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper, Clock clock) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
        this.clock = clock == null ? Clock.systemUTC() : clock;
    }

    /**
     * 预热/校准优惠券元信息、剩余名额与用户已领计数到 Redis；不主动修改数据库 status。
     */
    public void preheat(CouponInfoCache info, int availableStock, Map<Long, Integer> receivedMap, Duration ttl) {
        preheat(info, availableStock, receivedMap, Set.of(), ttl);
    }

    /**
     * 并发安全地校准/预热优惠券库存：在 Redis Lua 内剔除已终态记录并保留并发在途预扣。
     */
    public void preheat(CouponInfoCache info, int availableStock, Map<Long, Integer> receivedMap,
                        Collection<Long> settledOrderIds, Duration ttl) {
        if (info == null || info.getId() == null) {
            return;
        }
        Duration effectiveTtl = normalizeTtl(ttl);
        Long couponId = info.getId();
        int finalAvailable;
        try {
            redisTemplate.delete(List.of(nullInfoKey(couponId), ACTIVE_EMPTY_KEY));
            redisTemplate.opsForValue().set(
                    infoKey(couponId), objectMapper.writeValueAsString(info), effectiveTtl);
            finalAvailable = InventorySnapshot.replace(
                    redisTemplate,
                    stockKey(couponId),
                    receivedKey(couponId),
                    PurchaseLedger.pendingKey(PurchaseLedger.COUPON, couponId),
                    PurchaseLedger.ACTIVE_PENDING_KEY,
                    PurchaseLedger.targetMember(PurchaseLedger.COUPON, couponId),
                    availableStock,
                    receivedMap,
                    settledOrderIds,
                    effectiveTtl);
            if (Integer.valueOf(2).equals(info.getStatus())) {
                addActiveId(couponId, info.getIssueBeginTime(), info.getCreateTime());
            } else {
                removeFromActiveIds(couponId);
            }
            localInfoCache.put(couponId, info);
        } catch (Exception e) {
            throw new IllegalStateException("优惠券预热 Redis 失败", e);
        }
        updateLocalSoldOut(couponId, finalAvailable);
    }

    /**
     * 将已预热的优惠券在缓存中切换为已启用（status=2）并加入活跃目录，绝不覆盖已有 stock/received。
     */
    public void enableInCache(CouponInfoCache info, Duration ttl) {
        if (info == null || info.getId() == null) {
            return;
        }
        localInfoCache.put(info.getId(), info);
        try {
            redisTemplate.delete(List.of(nullInfoKey(info.getId()), ACTIVE_EMPTY_KEY));
            redisTemplate.opsForValue().set(
                    infoKey(info.getId()), objectMapper.writeValueAsString(info), normalizeTtl(ttl));
            addActiveId(info.getId(), info.getIssueBeginTime(), info.getCreateTime());
        } catch (Exception e) {
            log.warn("启用优惠券更新 Redis 缓存失败，couponId={}", info.getId(), e);
        }
    }

    /**
     * 暂停发放：从活跃目录移除并清理 info/stock 与本机挡板，但保留 received Hash 以防恢复发放后突破限领。
     */
    public void pauseInCache(Long couponId) {
        evictActiveAndStock(couponId);
    }

    /**
     * 活动结束下线：从活跃目录移除并清理 info/stock 与本机挡板。
     */
    public void evictEnded(Long couponId) {
        evictActiveAndStock(couponId);
    }

    private void evictActiveAndStock(Long couponId) {
        if (couponId == null) {
            return;
        }
        soldOutCache.invalidate(couponId);
        localInfoCache.invalidate(couponId);
        removeFromActiveIds(couponId);
        try {
            redisTemplate.delete(List.of(infoKey(couponId), stockKey(couponId), nullInfoKey(couponId)));
        } catch (Exception e) {
            log.warn("清理优惠券缓存失败，couponId={}", couponId, e);
        }
    }

    public void cacheInfo(CouponInfoCache info, Duration ttl) {
        if (info == null || info.getId() == null) {
            return;
        }
        localInfoCache.put(info.getId(), info);
        try {
            redisTemplate.delete(nullInfoKey(info.getId()));
            redisTemplate.opsForValue().set(
                    infoKey(info.getId()), objectMapper.writeValueAsString(info), normalizeTtl(ttl));
        } catch (Exception e) {
            log.warn("回写优惠券信息缓存失败，couponId={}", info.getId(), e);
        }
    }

    public boolean isNullInfoCached(Long couponId) {
        try {
            return Boolean.TRUE.equals(redisTemplate.hasKey(nullInfoKey(couponId)));
        } catch (Exception e) {
            return false;
        }
    }

    public void cacheNullInfo(Long couponId) {
        localInfoCache.invalidate(couponId);
        try {
            redisTemplate.opsForValue().set(nullInfoKey(couponId), "1", NULL_INFO_TTL);
        } catch (Exception e) {
            log.warn("写入优惠券空值占位失败，couponId={}", couponId, e);
        }
    }

    /**
     * 读取活跃优惠券 ID 列表；Redis 异常返回 null 供调用方降级 DB。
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
            log.warn("读取活跃优惠券索引失败", e);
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
     * 回源重建活跃索引与元信息（绝不覆盖已有库存）。
     */
    public void replaceActiveCache(List<CouponInfoCache> infos) {
        try {
            if (infos == null || infos.isEmpty()) {
                redisTemplate.delete(ACTIVE_IDS_KEY);
                redisTemplate.opsForValue().set(ACTIVE_EMPTY_KEY, "1", ACTIVE_EMPTY_TTL);
                return;
            }
            redisTemplate.delete(ACTIVE_EMPTY_KEY);
            for (CouponInfoCache info : infos) {
                cacheInfo(info, ttlFor(info.getIssueEndTime()));
                addActiveId(info.getId(), info.getIssueBeginTime(), info.getCreateTime());
            }
        } catch (Exception e) {
            log.warn("重建活跃优惠券列表缓存失败", e);
        }
    }

    public void removeFromActiveIds(Long couponId) {
        if (couponId == null) {
            return;
        }
        try {
            ZSetOperations<String, String> zSet = redisTemplate.opsForZSet();
            if (zSet != null) {
                zSet.remove(ACTIVE_IDS_KEY, String.valueOf(couponId));
            }
        } catch (Exception e) {
            log.warn("从活跃列表移除优惠券失败，couponId={}", couponId, e);
        }
    }

    public Map<Long, CouponInfoCache> readInfosBatch(List<Long> ids) {
        Map<Long, CouponInfoCache> map = new HashMap<>();
        if (ids == null || ids.isEmpty()) {
            return map;
        }
        List<Long> missingIds = new ArrayList<>();
        for (Long id : ids) {
            if (id == null) {
                continue;
            }
            CouponInfoCache local = localInfoCache.getIfPresent(id);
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
                        CouponInfoCache info = objectMapper.readValue(json, CouponInfoCache.class);
                        Long id = missingIds.get(i);
                        localInfoCache.put(id, info);
                        map.put(id, info);
                    } catch (Exception parseEx) {
                        log.warn("解析优惠券元信息缓存失败，couponId={}", missingIds.get(i), parseEx);
                    }
                }
            }
        } catch (Exception e) {
            log.warn("批量读取优惠券元信息缓存失败", e);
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
            log.warn("批量读取优惠券剩余名额缓存失败", e);
        }
        return map;
    }

    public CouponInfoCache readInfo(Long couponId) {
        if (couponId == null) {
            return null;
        }
        CouponInfoCache local = localInfoCache.getIfPresent(couponId);
        if (local != null) {
            return local;
        }
        try {
            String json = redisTemplate.opsForValue().get(infoKey(couponId));
            if (json == null) {
                return null;
            }
            CouponInfoCache info = objectMapper.readValue(json, CouponInfoCache.class);
            localInfoCache.put(couponId, info);
            return info;
        } catch (Exception e) {
            log.warn("读取优惠券信息缓存失败，couponId={}", couponId, e);
            return null;
        }
    }

    public Integer readStock(Long couponId) {
        try {
            String val = redisTemplate.opsForValue().get(stockKey(couponId));
            return val == null ? null : Integer.valueOf(val);
        } catch (Exception e) {
            log.warn("读取优惠券剩余名额失败，couponId={}", couponId, e);
            return null;
        }
    }

    public int readUserReceived(Long couponId, Long userId) {
        if (userId == null) {
            return 0;
        }
        try {
            Object val = redisTemplate.opsForHash().get(receivedKey(couponId), String.valueOf(userId));
            return val == null ? 0 : Integer.parseInt(String.valueOf(val));
        } catch (Exception e) {
            log.warn("读取用户已领优惠券数量失败，couponId={}, userId={}", couponId, userId, e);
            return 0;
        }
    }

    /**
     * 批量读取用户在多张优惠券上的已领数量（多张券走单次 Pipeline 合并请求）。
     */
    public Map<Long, Integer> readUserReceivedBatch(List<Long> couponIds, Long userId) {
        Map<Long, Integer> map = new HashMap<>();
        if (userId == null || couponIds == null || couponIds.isEmpty()) {
            return map;
        }
        if (couponIds.size() == 1) {
            Long id = couponIds.get(0);
            if (id != null) {
                map.put(id, readUserReceived(id, userId));
            }
            return map;
        }
        String uid = String.valueOf(userId);
        try {
            List<Object> results = redisTemplate.executePipelined((RedisCallback<Object>) connection -> {
                StringRedisConnection strConn = (StringRedisConnection) connection;
                for (Long id : couponIds) {
                    if (id != null) {
                        strConn.hGet(receivedKey(id), uid);
                    }
                }
                return null;
            });
            List<Long> nonNullIds = couponIds.stream().filter(id -> id != null).toList();
            if (results != null && results.size() == nonNullIds.size()) {
                for (int i = 0; i < nonNullIds.size(); i++) {
                    Object val = results.get(i);
                    int cnt = val == null ? 0 : Integer.parseInt(String.valueOf(val));
                    map.put(nonNullIds.get(i), cnt);
                }
                return map;
            }
        } catch (Exception e) {
            log.warn("Pipeline 批量读取优惠券已领数量失败，降级逐条查询，userId={}", userId, e);
        }
        for (Long id : couponIds) {
            if (id != null) {
                map.put(id, readUserReceived(id, userId));
            }
        }
        return map;
    }

    public boolean isLocalSoldOut(Long couponId) {
        return getLocalSoldOutAt(couponId) != null;
    }

    /** 返回本机售罄挡板记录的首次售罄毫秒时间戳；未领完或已过期返回 null。 */
    public Long getLocalSoldOutAt(Long couponId) {
        return couponId == null ? null : soldOutCache.getIfPresent(couponId);
    }

    public void clearLocalSoldOut(Long couponId) {
        if (couponId != null) {
            soldOutCache.invalidate(couponId);
        }
    }

    /** 记录本机售罄时间戳（窗口内保留最早观测到的售罄时刻，防止并发重复标记把放行时间窗向后推）。 */
    public void markLocalSoldOut(Long couponId) {
        if (couponId != null) {
            soldOutCache.asMap().putIfAbsent(couponId, clock.millis());
        }
    }

    public boolean tryLockReheat(Long couponId) {
        try {
            return Boolean.TRUE.equals(
                    redisTemplate.opsForValue().setIfAbsent(reheatLockKey(couponId), "1", REHEAT_LOCK_TTL));
        } catch (Exception e) {
            return false;
        }
    }

    public void unlockReheat(Long couponId) {
        try {
            redisTemplate.delete(reheatLockKey(couponId));
        } catch (Exception e) {
            log.warn("释放优惠券预热锁失败，couponId={}", couponId, e);
        }
    }

    public Duration ttlFor(LocalDateTime issueEndTime) {
        if (issueEndTime == null) {
            return DEFAULT_LONG_TTL;
        }
        Duration d = Duration.between(LocalDateTime.now(), issueEndTime).plusDays(1);
        return d.isNegative() || d.isZero() ? Duration.ofHours(1) : d;
    }

    private void addActiveId(Long couponId, LocalDateTime issueBeginTime, LocalDateTime createTime) {
        ZSetOperations<String, String> zSet = redisTemplate.opsForZSet();
        if (zSet == null) {
            return;
        }
        LocalDateTime sortTime = issueBeginTime != null ? issueBeginTime : createTime;
        double score = sortTime == null
                ? System.currentTimeMillis()
                : sortTime.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli();
        zSet.add(ACTIVE_IDS_KEY, String.valueOf(couponId), score);
    }

    private void updateLocalSoldOut(Long couponId, int availableStock) {
        if (availableStock <= 0) {
            markLocalSoldOut(couponId);
        } else {
            clearLocalSoldOut(couponId);
        }
    }

    private Duration normalizeTtl(Duration ttl) {
        return ttl == null || ttl.isNegative() || ttl.isZero() ? DEFAULT_LONG_TTL : ttl;
    }

    private String infoKey(Long couponId) {
        return INFO_KEY_PREFIX + couponId;
    }

    private String nullInfoKey(Long couponId) {
        return INFO_NULL_KEY_PREFIX + couponId;
    }

    String stockKey(Long couponId) {
        return STOCK_KEY_PREFIX + couponId;
    }

    String receivedKey(Long couponId) {
        return RECEIVED_KEY_PREFIX + couponId;
    }


    private String reheatLockKey(Long couponId) {
        return REHEAT_LOCK_KEY_PREFIX + couponId;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    @JsonIgnoreProperties(ignoreUnknown = true)
    public static class CouponInfoCache {
        private Long id;
        private String name;
        private Integer discountType;
        private Integer discountValue;
        private Integer totalNum;
        private Integer userLimit;
        private LocalDateTime issueBeginTime;
        private LocalDateTime issueEndTime;
        private Integer termDays;
        private Integer status;
        private LocalDateTime createTime;
    }
}
