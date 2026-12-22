/*
 * 职责：商品详情与库存缓存，负责详情 L1/L2 缓存与短 TTL 库存 Cache-Aside 读取、布隆/空值防穿透，以及 Pub/Sub 跨节点失效广播。
 * 所属层：service
 * 被谁调用：ProductService（详情查询与商品写路径）、OrderService（库存缓存失效）、ProductCachePubSubConfig（Pub/Sub 广播订阅）
 * 依赖：StringRedisTemplate、ObjectMapper、RedissonClient、ProductMapper、ProductCategoryMapper、ProductBloomFilterService
 */

package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductDetailVO;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import lombok.Data;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.beans.BeanUtils;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;

/**
 * 详情缓存排除 stock/sold，Redis TTL 为 30~35 分钟（叠加随机抖动防雪崩）；L1 未命中时先经布隆过滤器与 60 秒空值哨兵防穿透，
 * 回源使用 JVM SingleFlight、Redisson 锁和锁内双重检查。
 * 库存单独缓存 5 秒，回源仅使用单机 SingleFlight + 轻量列查询，不加分布式锁以减少常规请求开销。
 * MySQL 始终是交易权威数据源。
 */
@Service
@Slf4j
public class ProductCacheService {

    public static final String DETAIL_EVICT_CHANNEL = "yuedong:product:detail:evict";
    static final String DETAIL_NULL_SENTINEL = "__NULL__";
    static final Duration DETAIL_NULL_TTL = Duration.ofSeconds(60);

    private static final String DETAIL_KEY_PREFIX = "yuedong:product:detail:";
    private static final String STOCK_KEY_PREFIX = "yuedong:product:stock:";
    private static final String DETAIL_LOCK_PREFIX = "yuedong:lock:product:detail:";
    private static final Duration DETAIL_TTL = Duration.ofMinutes(30);
    private static final Duration STOCK_TTL = Duration.ofSeconds(5);
    private static final long LOCK_WAIT_MILLIS = 50;

    private final String nodeId = UUID.randomUUID().toString().substring(0, 8);
    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final RedissonClient redissonClient;
    private final ProductMapper productMapper;
    private final ProductCategoryMapper categoryMapper;
    private final ProductBloomFilterService productBloomFilterService;
    private final SingleFlight<ProductSnapshot> details = new SingleFlight<>();
    private final SingleFlight<ProductStockCache> stocks = new SingleFlight<>();
    /** 商品基础详情本地缓存（TTL 5 秒，不含实时 stock/sold，库存仍直查 Redis）。 */
    private final Cache<Long, ProductDetailCache> localDetailCache = Caffeine.newBuilder()
            .maximumSize(1_000)
            .expireAfterWrite(Duration.ofSeconds(5))
            .build();

    public ProductCacheService(
            StringRedisTemplate redisTemplate,
            ObjectMapper objectMapper,
            RedissonClient redissonClient,
            ProductMapper productMapper,
            ProductCategoryMapper categoryMapper,
            ProductBloomFilterService productBloomFilterService) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
        this.redissonClient = redissonClient;
        this.productMapper = productMapper;
        this.categoryMapper = categoryMapper;
        this.productBloomFilterService = productBloomFilterService;
    }

    /**
     * 查询上架商品详情，并合并独立库存缓存。
     */
    public ProductDetailVO getDetail(Long productId) {
        ProductDetailCache detail = localDetailCache.getIfPresent(productId);
        ProductStockCache stock = null;
        if (detail == null) {
            ProductSnapshot snapshot = loadDetail(productId);
            detail = snapshot.detail();
            stock = snapshot.stock();
        }
        if (stock == null) {
            stock = resolveStock(productId);
        }
        if (stock == null) {
            evictDetail(productId);
            throw notFound();
        }
        return merge(detail, stock);
    }

    /**
     * 删除商品详情缓存，并通过 Redis Pub/Sub 广播集群其他节点立即失效本地 Caffeine L1。
     *
     * <p>顺序严格为：先清本机 L1 → 再删 Redis L2 → 最后发 Pub/Sub 广播，
     * 避免其他节点收到广播后立刻回源读到尚未删除的旧 Redis 数据。</p>
     */
    public void evictDetail(Long productId) {
        evictLocalDetail(productId);
        deleteQuietly(detailKey(productId));
        publishDetailEvictQuietly(productId);
    }

    public void evictLocalDetail(Long productId) {
        if (productId != null) {
            localDetailCache.invalidate(productId);
        }
    }

    /**
     * 处理来自 Redis Pub/Sub 的详情失效广播，支持 "<senderNodeId>:<productId>" 以及运维手工发布的 "<productId>"。
     */
    public void handleDetailEvictMessage(String payload) {
        if (payload == null || payload.isBlank()) {
            return;
        }
        String trimmed = payload.trim();
        String idPart = trimmed;
        int separatorIndex = trimmed.indexOf(':');
        if (separatorIndex >= 0) {
            String senderNodeId = trimmed.substring(0, separatorIndex);
            if (nodeId.equals(senderNodeId)) {
                return;
            }
            idPart = trimmed.substring(separatorIndex + 1);
        }
        try {
            Long productId = Long.valueOf(idPart);
            evictLocalDetail(productId);
        } catch (NumberFormatException e) {
            log.warn("忽略非法商品详情失效广播消息，payload={}", payload);
        }
    }

    public void evictStock(Long productId) {
        deleteQuietly(stockKey(productId));
    }

    public void evictAll(Long productId) {
        evictDetail(productId);
        evictStock(productId);
    }

    private ProductSnapshot loadDetail(Long productId) {
        if (!productBloomFilterService.mightContain(productId)) {
            throw notFound();
        }
        DetailReadResult redisResult = readDetailFromRedis(productId);
        if (redisResult.nullMarker()) {
            throw notFound();
        }
        if (redisResult.detail() != null) {
            return new ProductSnapshot(redisResult.detail(), null);
        }
        ProductSnapshot snapshot = details.load(productId, () -> loadDetailWithLock(productId));
        if (snapshot == null) {
            throw notFound();
        }
        return snapshot;
    }

    private ProductStockCache resolveStock(Long productId) {
        ProductStockCache cached = readStock(productId);
        if (cached != null) {
            return cached;
        }
        return stocks.load(productId, () -> loadStockWithoutLock(productId));
    }

    private DetailReadResult readDetailFromRedis(Long productId) {
        String key = detailKey(productId);
        String json = read(key);
        if (json == null) {
            return DetailReadResult.miss();
        }
        if (DETAIL_NULL_SENTINEL.equals(json)) {
            return DetailReadResult.nullHit();
        }
        ProductDetailCache detail = parseOrEvict(key, json, ProductDetailCache.class, "详情");
        if (detail == null) {
            return DetailReadResult.miss();
        }
        localDetailCache.put(productId, detail);
        return DetailReadResult.hit(detail);
    }

    private ProductStockCache readStock(Long productId) {
        String key = stockKey(productId);
        String json = read(key);
        return json == null ? null : parseOrEvict(key, json, ProductStockCache.class, "库存");
    }

    private <T> T parseOrEvict(String key, String json, Class<T> type, String label) {
        try {
            return objectMapper.readValue(json, type);
        } catch (Exception e) {
            log.warn("商品{}缓存内容损坏，删除后回源 MySQL，key={}", label, key, e);
            deleteQuietly(key);
            return null;
        }
    }

    private ProductSnapshot loadDetailWithLock(Long productId) {
        RLock lock = redissonClient.getLock(detailLockKey(productId));
        boolean locked = tryAcquireDetailLock(lock, productId);
        try {
            return readOrLoadDetail(productId, locked);
        } finally {
            if (locked) {
                unlockQuietly(lock, productId);
            }
        }
    }

    private boolean tryAcquireDetailLock(RLock lock, Long productId) {
        try {
            return lock.tryLock(LOCK_WAIT_MILLIS, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("商品详情缓存重建加锁被中断，productId={}", productId, e);
            return false;
        } catch (Exception e) {
            log.warn("商品详情缓存重建加锁失败，productId={}", productId, e);
            return false;
        }
    }

    private ProductSnapshot readOrLoadDetail(Long productId, boolean populateCache) {
        DetailReadResult existing = readDetailFromRedis(productId);
        if (existing.nullMarker()) {
            return null;
        }
        if (existing.detail() != null) {
            return new ProductSnapshot(existing.detail(), readStock(productId));
        }
        return loadDetailFromDatabase(productId, populateCache);
    }

    private ProductSnapshot loadDetailFromDatabase(Long productId, boolean populateCache) {
        Product product = productMapper.selectById(productId);
        if (!isOnSale(product)) {
            if (populateCache) {
                writeNullDetailMarker(productId);
            }
            return null;
        }
        ProductCategory category = categoryMapper.selectById(product.getCategoryId());
        ProductDetailCache detail = toDetailCache(product, category);
        ProductStockCache stock = toStockCache(product);
        if (populateCache) {
            localDetailCache.put(productId, detail);
            writeCache(detailKey(productId), detail, DETAIL_TTL.plusSeconds(ThreadLocalRandom.current().nextLong(0, 301)));
            writeCache(stockKey(productId), stock, STOCK_TTL);
        }
        return new ProductSnapshot(detail, stock);
    }

    private ProductStockCache loadStockWithoutLock(Long productId) {
        ProductStockCache existing = readStock(productId);
        if (existing != null) {
            return existing;
        }
        Product product = productMapper.selectStockSnapshotById(productId);
        if (!isOnSale(product)) {
            return null;
        }
        ProductStockCache stock = toStockCache(product);
        writeCache(stockKey(productId), stock, STOCK_TTL);
        return stock;
    }

    private boolean isOnSale(Product product) {
        return product != null && product.getStatus() != null && product.getStatus() == 1;
    }

    private ProductDetailCache toDetailCache(Product product, ProductCategory category) {
        ProductDetailCache cache = new ProductDetailCache();
        cache.setId(product.getId());
        cache.setCategoryId(product.getCategoryId());
        cache.setCategoryName(category == null ? null : category.getName());
        cache.setName(product.getName());
        cache.setPrice(product.getPrice());
        cache.setCoverUrl(product.getCoverUrl());
        cache.setDetail(product.getDetail());
        cache.setStatus(product.getStatus());
        return cache;
    }

    private ProductStockCache toStockCache(Product product) {
        ProductStockCache cache = new ProductStockCache();
        cache.setStock(product.getStock());
        cache.setSold(product.getSold());
        return cache;
    }

    private void writeCache(String key, Object value, Duration ttl) {
        try {
            redisTemplate.opsForValue().set(key, objectMapper.writeValueAsString(value), ttl);
        } catch (Exception e) {
            log.warn("写入商品缓存失败，key={}", key, e);
        }
    }

    private void writeNullDetailMarker(Long productId) {
        String key = detailKey(productId);
        try {
            redisTemplate.opsForValue().set(key, DETAIL_NULL_SENTINEL, DETAIL_NULL_TTL);
        } catch (Exception e) {
            log.warn("写入商品详情空值哨兵失败，key={}", key, e);
        }
    }

    private String read(String key) {
        try {
            return redisTemplate.opsForValue().get(key);
        } catch (Exception e) {
            log.warn("读取商品缓存失败，回源 MySQL，key={}", key, e);
            return null;
        }
    }

    private ProductDetailVO merge(ProductDetailCache detail, ProductStockCache stock) {
        ProductDetailVO vo = new ProductDetailVO();
        BeanUtils.copyProperties(detail, vo);
        vo.setStock(stock.getStock());
        vo.setSold(stock.getSold());
        return vo;
    }

    private BizException notFound() {
        return new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在或已下架");
    }

    private void unlockQuietly(RLock lock, Long productId) {
        try {
            if (lock.isHeldByCurrentThread()) {
                lock.unlock();
            }
        } catch (Exception e) {
            log.warn("商品详情缓存重建锁释放失败，productId={}", productId, e);
        }
    }

    private void deleteQuietly(String key) {
        try {
            redisTemplate.delete(key);
        } catch (Exception e) {
            log.warn("删除商品缓存失败，key={}", key, e);
        }
    }

    private void publishDetailEvictQuietly(Long productId) {
        if (productId == null) {
            return;
        }
        try {
            redisTemplate.convertAndSend(DETAIL_EVICT_CHANNEL, nodeId + ":" + productId);
        } catch (Exception e) {
            log.warn("广播商品详情本地缓存失效失败，由 5 秒 L1 TTL 兜底，productId={}", productId, e);
        }
    }

    String currentNodeId() {
        return nodeId;
    }

    private String detailKey(Long productId) {
        return DETAIL_KEY_PREFIX + productId;
    }

    private String detailLockKey(Long productId) {
        return DETAIL_LOCK_PREFIX + productId;
    }

    private String stockKey(Long productId) {
        return STOCK_KEY_PREFIX + productId;
    }

    private record ProductSnapshot(ProductDetailCache detail, ProductStockCache stock) {
    }

    private record DetailReadResult(ProductDetailCache detail, boolean nullMarker) {
        private static DetailReadResult miss() {
            return new DetailReadResult(null, false);
        }

        private static DetailReadResult nullHit() {
            return new DetailReadResult(null, true);
        }

        private static DetailReadResult hit(ProductDetailCache detail) {
            return new DetailReadResult(detail, false);
        }
    }

    /**
     * 详情缓存值，不包含高频变化的库存与销量。
     */
    @Data
    private static class ProductDetailCache {
        private Long id;
        private Long categoryId;
        private String categoryName;
        private String name;
        private Integer price;
        private String coverUrl;
        private String detail;
        private Integer status;
    }

    /**
     * 库存缓存值，仅保存详情页展示需要的库存与销量。
     */
    @Data
    private static class ProductStockCache {
        private Integer stock;
        private Integer sold;
    }
}
