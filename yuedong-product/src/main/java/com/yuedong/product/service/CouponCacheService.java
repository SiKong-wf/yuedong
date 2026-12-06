/*
 * 职责：优惠券 Redis 缓存与 Lua 原子预扣/补偿组件，管理活跃券索引、穿透空占位、元信息、剩余名额、个人已领计数、MQ 上下文与本机售罄挡板。
 * 所属层：service（缓存与并发控制组件）
 * 被谁调用：CouponService、CouponReceiveConsumer、SeckillMqCallbackRegistrar
 * 依赖：StringRedisTemplate、ObjectMapper、lua/coupon_receive.lua、lua/coupon_rollback.lua
 */
package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.connection.StringRedisConnection;
import org.springframework.data.redis.core.RedisCallback;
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

/**
 * 优惠券缓存与原子名额服务。
 */
@Slf4j
@Service
public class CouponCacheService {

    public static final String INFO_KEY_PREFIX = "yuedong:coupon:info:";
    public static final String INFO_NULL_KEY_PREFIX = "yuedong:coupon:info:null:";
    public static final String STOCK_KEY_PREFIX = "yuedong:coupon:stock:";
    public static final String RECEIVED_KEY_PREFIX = "yuedong:coupon:received:";
    public static final String ACTIVE_IDS_KEY = "yuedong:coupon:active:ids";
    public static final String ACTIVE_EMPTY_KEY = "yuedong:coupon:active:empty";
    public static final String MQ_PENDING_KEY_PREFIX = "yuedong:coupon:mq:pending:";
    public static final String REHEAT_LOCK_KEY_PREFIX = "yuedong:lock:coupon:reheat:";

    private static final Duration NULL_INFO_TTL = Duration.ofSeconds(60);
    private static final Duration ACTIVE_EMPTY_TTL = Duration.ofSeconds(30);
    private static final Duration MQ_PENDING_TTL = Duration.ofMinutes(5);
    private static final Duration REHEAT_LOCK_TTL = Duration.ofSeconds(10);
    private static final Duration DEFAULT_LONG_TTL = Duration.ofDays(7);

    private static final RedisScript<Long> RECEIVE_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/coupon_receive.lua"), Long.class);
    private static final RedisScript<Long> ROLLBACK_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/coupon_rollback.lua"), Long.class);

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    /** 本机售罄挡板（Caffeine 限容并带兜底过期，防止残留永久脏标记）。 */
    private final Cache<Long, Boolean> soldOutCache = Caffeine.newBuilder()
            .maximumSize(1_000)
            .expireAfterWrite(Duration.ofMinutes(10))
            .build();
    /** 券模板只读元信息本地缓存（TTL 5 秒，前置在 Redis 之前，省去高频 JSON 反序列化）。 */
    private final Cache<Long, CouponInfoCache> localInfoCache = Caffeine.newBuilder()
            .maximumSize(500)
            .expireAfterWrite(Duration.ofSeconds(5))
            .build();
    /** MQ 发送确认上下文（Confirm/Return 仅回调当前发送实例，本机 Caffeine 暂存免去写 Redis）。 */
    private final Cache<Long, MqPendingContext> mqPendingCache = Caffeine.newBuilder()
            .maximumSize(10_000)
            .expireAfterWrite(MQ_PENDING_TTL)
            .build();

    public CouponCacheService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
    }

    /**
     * 预热/校准优惠券元信息、剩余名额与用户已领计数到 Redis；不主动修改数据库 status。
     */
    public void preheat(CouponInfoCache info, int availableStock, Map<Long, Integer> receivedMap, Duration ttl) {
        if (info == null || info.getId() == null) {
            return;
        }
        Duration effectiveTtl = normalizeTtl(ttl);
        Long couponId = info.getId();
        try {
            redisTemplate.delete(List.of(nullInfoKey(couponId), ACTIVE_EMPTY_KEY));
            redisTemplate.opsForValue().set(
                    infoKey(couponId), objectMapper.writeValueAsString(info), effectiveTtl);
            redisTemplate.opsForValue().set(
                    stockKey(couponId), String.valueOf(Math.max(availableStock, 0)), effectiveTtl);
            rebuildReceivedHash(couponId, receivedMap, effectiveTtl);
            if (Integer.valueOf(2).equals(info.getStatus())) {
                addActiveId(couponId, info.getIssueBeginTime(), info.getCreateTime());
            } else {
                removeFromActiveIds(couponId);
            }
            localInfoCache.put(couponId, info);
        } catch (Exception e) {
            throw new IllegalStateException("优惠券预热 Redis 失败", e);
        }
        updateLocalSoldOut(couponId, availableStock);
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
        return couponId != null && Boolean.TRUE.equals(soldOutCache.getIfPresent(couponId));
    }

    public void clearLocalSoldOut(Long couponId) {
        if (couponId != null) {
            soldOutCache.invalidate(couponId);
        }
    }

    /**
     * 执行 Lua 脚本原子校验限领并预扣发放名额。
     *
     * @return 1 成功 / -1 已领完或未预热 / -2 超出每人限领
     */
    public long deduct(Long couponId, Long userId, int userLimit) {
        Long res = redisTemplate.execute(
                RECEIVE_SCRIPT,
                List.of(stockKey(couponId), receivedKey(couponId)),
                String.valueOf(userId),
                String.valueOf(userLimit));
        long code = res == null ? -1L : res;
        if (code == -1L) {
            soldOutCache.put(couponId, Boolean.TRUE);
        }
        return code;
    }

    /**
     * 反向补偿：退回 Redis 优惠券名额与用户已领次数，并清除本机售罄挡板。
     */
    public void rollback(Long couponId, Long userId) {
        if (couponId == null || userId == null) {
            return;
        }
        soldOutCache.invalidate(couponId);
        try {
            redisTemplate.execute(
                    ROLLBACK_SCRIPT,
                    List.of(stockKey(couponId), receivedKey(couponId)),
                    String.valueOf(userId));
        } catch (Exception e) {
            log.warn("优惠券 Redis 名额补偿失败，couponId={}, userId={}", couponId, userId, e);
        }
    }

    /**
     * 暂存 MQ 发送确认上下文到本机 Caffeine，供 Confirm ack=false 或 Return 退回时单次原子取出补偿。
     */
    public void recordMqPending(Long userCouponId, Long couponId, Long userId) {
        if (userCouponId == null) {
            return;
        }
        mqPendingCache.put(userCouponId, new MqPendingContext(couponId, userId));
    }

    /**
     * 原子消费本机 MQ 发送确认上下文，防止 Confirm 与 Return 同时触发重复回滚。
     */
    public MqPendingContext consumeMqPending(Long userCouponId) {
        if (userCouponId == null) {
            return null;
        }
        return mqPendingCache.asMap().remove(userCouponId);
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

    private void rebuildReceivedHash(Long couponId, Map<Long, Integer> receivedMap, Duration effectiveTtl) {
        String rKey = receivedKey(couponId);
        if (receivedMap == null) {
            redisTemplate.expire(rKey, effectiveTtl);
            return;
        }
        redisTemplate.delete(rKey);
        if (!receivedMap.isEmpty()) {
            Map<String, String> hashValues = new HashMap<>(receivedMap.size());
            receivedMap.forEach((uid, count) -> {
                if (uid != null && count != null && count > 0) {
                    hashValues.put(String.valueOf(uid), String.valueOf(count));
                }
            });
            if (!hashValues.isEmpty()) {
                redisTemplate.opsForHash().putAll(rKey, hashValues);
                redisTemplate.expire(rKey, effectiveTtl);
            }
        }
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
            soldOutCache.put(couponId, Boolean.TRUE);
        } else {
            soldOutCache.invalidate(couponId);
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

    private String stockKey(Long couponId) {
        return STOCK_KEY_PREFIX + couponId;
    }

    private String receivedKey(Long couponId) {
        return RECEIVED_KEY_PREFIX + couponId;
    }

    private String mqPendingKey(Long userCouponId) {
        return MQ_PENDING_KEY_PREFIX + userCouponId;
    }

    private String reheatLockKey(Long couponId) {
        return REHEAT_LOCK_KEY_PREFIX + couponId;
    }

    /**
     * 券模板静态元信息缓存载体。
     */
    @Data
    @NoArgsConstructor
    @AllArgsConstructor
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
        private LocalDateTime termBeginTime;
        private LocalDateTime termEndTime;
        private Integer status;
        private LocalDateTime createTime;
    }

    /**
     * MQ 发送确认回滚上下文。
     */
    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class MqPendingContext {
        private Long couponId;
        private Long userId;
    }
}
