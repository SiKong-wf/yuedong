/*
 * 职责：商品 ID 分布式布隆过滤器，负责冷启动异步预热、每周定时双版本无感重建、新增增量写入与异常降级放行。
 * 所属层：service
 * 被谁调用：ProductCacheService（详情读路径前置防穿透）、ProductService（商品新增/重新上架同步）、ProductBloomWarmupRunner（启动预热）
 * 依赖：RedissonClient、StringRedisTemplate、ProductMapper、cacheRebuildExecutor
 */

package com.yuedong.product.service;

import com.yuedong.product.mapper.ProductMapper;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RBloomFilter;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * 商品 ID 分布式布隆过滤器服务。
 *
 * <p>使用 Redisson RBloomFilter 存储上架商品 ID（默认容量 10 万、误判率 1%），
 * 通过“版本指针”实现每周一次的双版本无感重建（避免直接 RENAME 导致 Redisson config Key 失配）。
 * 预热未完成、总开关关闭或 Redis 异常时一律 fail-open 放行，绝不误杀合法商品。</p>
 */
@Service
@Slf4j
public class ProductBloomFilterService {

    static final String ACTIVE_POINTER_KEY = "yuedong:bloom:product:active";
    static final String BUILDING_POINTER_KEY = "yuedong:bloom:product:building";
    static final String FILTER_KEY_PREFIX = "yuedong:bloom:product:id:";
    static final String INIT_LOCK_KEY = "yuedong:lock:bloom:product:init";
    static final String REBUILD_LOCK_KEY = "yuedong:lock:bloom:product:rebuild";

    private static final int SCAN_BATCH_SIZE = 1_000;
    private static final long ACTIVE_CACHE_TTL_MILLIS = 5_000L;
    private static final long NULL_ACTIVE_CACHE_TTL_MILLIS = 1_000L;
    private static final Duration BUILDING_POINTER_TTL = Duration.ofMinutes(5);
    private static final long DEFAULT_OLD_FILTER_DELETE_DELAY_MILLIS = 10_000L;

    private final RedissonClient redissonClient;
    private final StringRedisTemplate redisTemplate;
    private final ProductMapper productMapper;
    private final Executor cacheRebuildExecutor;
    private final boolean enabled;
    private final long expectedInsertions;
    private final double falseProbability;
    private final long oldFilterDeleteDelayMillis;
    private final ScheduledExecutorService cleanupScheduler;

    private volatile ActivePointerSnapshot activePointerSnapshot;

    @Autowired
    public ProductBloomFilterService(
            RedissonClient redissonClient,
            StringRedisTemplate redisTemplate,
            ProductMapper productMapper,
            @Qualifier("cacheRebuildExecutor") Executor cacheRebuildExecutor,
            @Value("${yuedong.cache.bloom.enabled:true}") boolean enabled,
            @Value("${yuedong.cache.bloom.expected-insertions:100000}") long expectedInsertions,
            @Value("${yuedong.cache.bloom.false-probability:0.01}") double falseProbability) {
        this(redissonClient, redisTemplate, productMapper, cacheRebuildExecutor,
                enabled, expectedInsertions, falseProbability, DEFAULT_OLD_FILTER_DELETE_DELAY_MILLIS);
    }

    ProductBloomFilterService(
            RedissonClient redissonClient,
            StringRedisTemplate redisTemplate,
            ProductMapper productMapper,
            Executor cacheRebuildExecutor,
            boolean enabled,
            long expectedInsertions,
            double falseProbability,
            long oldFilterDeleteDelayMillis) {
        this.redissonClient = redissonClient;
        this.redisTemplate = redisTemplate;
        this.productMapper = productMapper;
        this.cacheRebuildExecutor = cacheRebuildExecutor;
        this.enabled = enabled;
        this.expectedInsertions = expectedInsertions;
        this.falseProbability = falseProbability;
        this.oldFilterDeleteDelayMillis = oldFilterDeleteDelayMillis;
        this.cleanupScheduler = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread thread = new Thread(r, "bloom-cleanup-");
            thread.setDaemon(true);
            return thread;
        });
    }

    @PreDestroy
    public void shutdown() {
        cleanupScheduler.shutdown();
    }

    /**
     * 判断商品 ID 是否可能存在。
     *
     * <p>null 或非正数 ID 直接拦截返回 false；开关关闭、预热未完成或 Redis 异常时 fail-open 返回 true。</p>
     */
    public boolean mightContain(Long productId) {
        if (productId == null || productId <= 0) {
            return false;
        }
        if (!enabled) {
            return true;
        }
        String activeName = getActiveFilterNameCached();
        if (!StringUtils.hasText(activeName)) {
            return true;
        }
        try {
            RBloomFilter<Long> bloomFilter = redissonClient.getBloomFilter(activeName);
            return bloomFilter.contains(productId);
        } catch (Exception e) {
            log.warn("布隆过滤器检查失败，降级放行，productId={}, filter={}", productId, activeName, e);
            return true;
        }
    }

    /**
     * 将新增或重新上架的商品 ID 写入布隆过滤器。
     *
     * <p>直接读 Redis 当前生效指针，若正处于每周重建窗口则同时双写正在构建的新版本，防止切换漏录。</p>
     */
    public void add(Long productId) {
        if (!enabled || productId == null || productId <= 0) {
            return;
        }
        try {
            String activeName = readRedisValue(ACTIVE_POINTER_KEY);
            if (StringUtils.hasText(activeName)) {
                redissonClient.<Long>getBloomFilter(activeName).add(productId);
                updateLocalActivePointer(activeName);
            }
            String buildingName = readRedisValue(BUILDING_POINTER_KEY);
            if (StringUtils.hasText(buildingName) && !Objects.equals(buildingName, activeName)) {
                redissonClient.<Long>getBloomFilter(buildingName).add(productId);
            }
        } catch (Exception e) {
            log.warn("写入商品布隆过滤器失败，productId={}", productId, e);
        }
    }

    /**
     * 应用启动后异步触发首次预热（若集群中已有生效版本则直接跳过）。
     */
    public void warmupAsync() {
        if (!enabled) {
            return;
        }
        try {
            cacheRebuildExecutor.execute(this::warmupIfNeeded);
        } catch (Exception e) {
            log.warn("提交商品布隆过滤器异步预热任务失败，将在预热完成前降级放行", e);
        }
    }

    /**
     * 首次预热：仅在 Redis 中尚无生效布隆指针时加分布式锁扫描上架商品并初始化。
     */
    public void warmupIfNeeded() {
        if (!enabled) {
            return;
        }
        String existingActive = readRedisValue(ACTIVE_POINTER_KEY);
        if (StringUtils.hasText(existingActive)) {
            updateLocalActivePointer(existingActive);
            return;
        }
        RLock lock = redissonClient.getLock(INIT_LOCK_KEY);
        boolean locked = tryLockImmediately(lock, "预热");
        if (!locked) {
            return;
        }
        try {
            String doubleChecked = readRedisValue(ACTIVE_POINTER_KEY);
            if (StringUtils.hasText(doubleChecked)) {
                updateLocalActivePointer(doubleChecked);
                return;
            }
            buildAndSwitchFilter(null);
        } catch (Exception e) {
            log.warn("商品布隆过滤器冷启动预热失败，将保持 fail-open 放行", e);
        } finally {
            unlockQuietly(lock, "预热");
        }
    }

    /**
     * 每周定时重建布隆过滤器（默认每周日凌晨 3:00），清理长期下架/删除商品残留位并重置误判率。
     */
    @Scheduled(cron = "${yuedong.cache.bloom.rebuild-cron:0 0 3 ? * SUN}")
    public void rebuildWeekly() {
        if (!enabled) {
            return;
        }
        RLock lock = redissonClient.getLock(REBUILD_LOCK_KEY);
        boolean locked = tryLockImmediately(lock, "每周重建");
        if (!locked) {
            return;
        }
        try {
            String oldActive = readRedisValue(ACTIVE_POINTER_KEY);
            buildAndSwitchFilter(oldActive);
        } catch (Exception e) {
            log.warn("每周定时重建商品布隆过滤器失败，继续沿用旧版本", e);
        } finally {
            unlockQuietly(lock, "每周重建");
        }
    }

    private void buildAndSwitchFilter(String oldActiveName) {
        String newFilterName = FILTER_KEY_PREFIX + System.currentTimeMillis() + "-"
                + UUID.randomUUID().toString().substring(0, 8);
        RBloomFilter<Long> newFilter = redissonClient.getBloomFilter(newFilterName);
        newFilter.tryInit(expectedInsertions, falseProbability);
        writeRedisValue(BUILDING_POINTER_KEY, newFilterName, BUILDING_POINTER_TTL);
        try {
            long lastId = 0L;
            long totalLoaded = 0L;
            while (true) {
                List<Long> batch = productMapper.selectOnSaleIdsAfter(lastId, SCAN_BATCH_SIZE);
                if (batch == null || batch.isEmpty()) {
                    break;
                }
                newFilter.add(batch);
                totalLoaded += batch.size();
                lastId = batch.get(batch.size() - 1);
                if (batch.size() < SCAN_BATCH_SIZE) {
                    break;
                }
            }
            // 切换前补扫一次重建窗口内新插入的上架商品（单调递增雪花 ID）
            List<Long> tailBatch = productMapper.selectOnSaleIdsAfter(lastId, SCAN_BATCH_SIZE);
            if (tailBatch != null && !tailBatch.isEmpty()) {
                newFilter.add(tailBatch);
                totalLoaded += tailBatch.size();
            }

            redisTemplate.opsForValue().set(ACTIVE_POINTER_KEY, newFilterName);
            updateLocalActivePointer(newFilterName);
            log.info("商品布隆过滤器构建并切换完成，active={}, loadedCount={}, old={}",
                    newFilterName, totalLoaded, oldActiveName);

            if (StringUtils.hasText(oldActiveName) && !Objects.equals(oldActiveName, newFilterName)) {
                scheduleDeleteOldFilter(oldActiveName);
            }
        } catch (Exception e) {
            deleteFilterQuietly(newFilterName);
            throw e;
        } finally {
            deleteRedisKeyQuietly(BUILDING_POINTER_KEY);
        }
    }

    private void scheduleDeleteOldFilter(String oldFilterName) {
        if (oldFilterDeleteDelayMillis <= 0) {
            deleteFilterQuietly(oldFilterName);
            return;
        }
        try {
            cleanupScheduler.schedule(() -> deleteFilterQuietly(oldFilterName),
                    oldFilterDeleteDelayMillis, TimeUnit.MILLISECONDS);
        } catch (Exception e) {
            log.warn("延迟删除旧布隆过滤器调度失败，立即尝试清理，oldFilter={}", oldFilterName, e);
            deleteFilterQuietly(oldFilterName);
        }
    }

    private void deleteFilterQuietly(String filterName) {
        try {
            redissonClient.getBloomFilter(filterName).delete();
        } catch (Exception e) {
            log.warn("清理旧商品布隆过滤器失败，filter={}", filterName, e);
        }
    }

    private String getActiveFilterNameCached() {
        long now = System.currentTimeMillis();
        ActivePointerSnapshot snapshot = activePointerSnapshot;
        if (snapshot != null && snapshot.expiresAtMillis() > now) {
            return snapshot.name();
        }
        String activeName = readRedisValue(ACTIVE_POINTER_KEY);
        long ttl = StringUtils.hasText(activeName) ? ACTIVE_CACHE_TTL_MILLIS : NULL_ACTIVE_CACHE_TTL_MILLIS;
        activePointerSnapshot = new ActivePointerSnapshot(activeName, now + ttl);
        return activeName;
    }

    private void updateLocalActivePointer(String activeName) {
        activePointerSnapshot = new ActivePointerSnapshot(activeName, System.currentTimeMillis() + ACTIVE_CACHE_TTL_MILLIS);
    }

    private boolean tryLockImmediately(RLock lock, String scene) {
        try {
            return lock.tryLock(0, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("商品布隆过滤器{}加锁被中断", scene, e);
            return false;
        } catch (Exception e) {
            log.warn("商品布隆过滤器{}加锁失败", scene, e);
            return false;
        }
    }

    private void unlockQuietly(RLock lock, String scene) {
        try {
            if (lock.isHeldByCurrentThread()) {
                lock.unlock();
            }
        } catch (Exception e) {
            log.warn("商品布隆过滤器{}释放锁失败", scene, e);
        }
    }

    private String readRedisValue(String key) {
        try {
            return redisTemplate.opsForValue().get(key);
        } catch (Exception e) {
            log.warn("读取布隆过滤器 Redis 指针失败，key={}", key, e);
            return null;
        }
    }

    private void writeRedisValue(String key, String value, Duration ttl) {
        try {
            redisTemplate.opsForValue().set(key, value, ttl);
        } catch (Exception e) {
            log.warn("写入布隆过滤器临时指针失败，key={}", key, e);
        }
    }

    private void deleteRedisKeyQuietly(String key) {
        try {
            redisTemplate.delete(key);
        } catch (Exception e) {
            log.warn("删除布隆过滤器临时指针失败，key={}", key, e);
        }
    }

    private record ActivePointerSnapshot(String name, long expiresAtMillis) {
    }
}
