/*
 * 职责：商品详情与库存缓存，负责长详情、短库存的 Cache-Aside 读取和缓存失效。
 * 所属层：service
 * 被谁调用：ProductService 详情查询、商品与订单写路径
 * 依赖：StringRedisTemplate、ObjectMapper、RedissonClient、ProductMapper、ProductCategoryMapper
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
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;

/**
 * 商品详情与库存缓存。
 *
 * <p>详情缓存排除 stock/sold，TTL 为 30±5 分钟；库存单独缓存 5 秒。
 * 两者均使用 Cache-Aside 同步重建，并通过 JVM 去重、Redisson 锁和锁内双重检查避免热点回源。
 * MySQL 始终是交易权威数据源。</p>
 */
@Service
@Slf4j
public class ProductCacheService {

    private static final String DETAIL_KEY_PREFIX = "yuedong:product:detail:";
    private static final String STOCK_KEY_PREFIX = "yuedong:product:stock:";
    private static final String DETAIL_LOCK_PREFIX = "yuedong:lock:product:detail:";
    private static final String STOCK_LOCK_PREFIX = "yuedong:lock:product:stock:";
    private static final Duration DETAIL_TTL = Duration.ofMinutes(30);
    private static final Duration STOCK_TTL = Duration.ofSeconds(5);
    private static final long LOCK_WAIT_MILLIS = 50;

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final RedissonClient redissonClient;
    private final ProductMapper productMapper;
    private final ProductCategoryMapper categoryMapper;
    private final Set<Long> rebuildingDetails = ConcurrentHashMap.newKeySet();
    private final Set<Long> rebuildingStocks = ConcurrentHashMap.newKeySet();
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
            ProductCategoryMapper categoryMapper) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
        this.redissonClient = redissonClient;
        this.productMapper = productMapper;
        this.categoryMapper = categoryMapper;
    }

    /**
     * 查询上架商品详情，并合并独立库存缓存。
     */
    public ProductDetailVO getDetail(Long productId) {
        ProductDetailCache detail = readDetail(productId);
        ProductStockCache stock = null;
        if (detail == null) {
            ProductSnapshot snapshot = loadDetailWithLock(productId);
            if (snapshot == null) {
                throw notFound();
            }
            detail = snapshot.detail();
            stock = snapshot.stock();
        }
        if (stock == null) {
            stock = readStock(productId);
        }
        if (stock == null) {
            stock = loadStockWithLock(productId);
        }
        if (stock == null) {
            evictDetail(productId);
            throw notFound();
        }
        return merge(detail, stock);
    }

    /**
     * 删除商品详情缓存。
     */
    public void evictDetail(Long productId) {
        localDetailCache.invalidate(productId);
        deleteQuietly(detailKey(productId));
    }

    /**
     * 删除商品库存缓存。
     */
    public void evictStock(Long productId) {
        deleteQuietly(stockKey(productId));
    }

    /**
     * 删除商品详情与库存缓存。
     */
    public void evictAll(Long productId) {
        evictDetail(productId);
        evictStock(productId);
    }

    private ProductDetailCache readDetail(Long productId) {
        ProductDetailCache local = localDetailCache.getIfPresent(productId);
        if (local != null) {
            return local;
        }
        String key = detailKey(productId);
        String json = read(key);
        if (json == null) {
            return null;
        }
        try {
            ProductDetailCache detail = objectMapper.readValue(json, ProductDetailCache.class);
            localDetailCache.put(productId, detail);
            return detail;
        } catch (Exception e) {
            log.warn("商品详情缓存内容损坏，删除后回源 MySQL，key={}", key, e);
            deleteQuietly(key);
            return null;
        }
    }

    private ProductStockCache readStock(Long productId) {
        String key = stockKey(productId);
        String json = read(key);
        if (json == null) {
            return null;
        }
        try {
            return objectMapper.readValue(json, ProductStockCache.class);
        } catch (Exception e) {
            log.warn("商品库存缓存内容损坏，删除后回源 MySQL，key={}", key, e);
            deleteQuietly(key);
            return null;
        }
    }

    private ProductSnapshot loadDetailWithLock(Long productId) {
        if (!rebuildingDetails.add(productId)) {
            ProductDetailCache existing = readDetail(productId);
            if (existing != null) {
                return new ProductSnapshot(existing, readStock(productId));
            }
            return loadDetailFromDatabase(productId, false);
        }
        try {
            RLock lock = redissonClient.getLock(detailLockKey(productId));
            boolean locked = false;
            try {
                locked = lock.tryLock(LOCK_WAIT_MILLIS, TimeUnit.MILLISECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                log.warn("商品详情缓存重建加锁被中断，productId={}", productId, e);
            } catch (Exception e) {
                log.warn("商品详情缓存重建加锁失败，productId={}", productId, e);
            }
            if (locked) {
                try {
                    ProductDetailCache existing = readDetail(productId);
                    if (existing != null) {
                        return new ProductSnapshot(existing, readStock(productId));
                    }
                    return loadDetailFromDatabase(productId, true);
                } finally {
                    unlockQuietly(lock, "详情", productId);
                }
            }
            ProductDetailCache existing = readDetail(productId);
            if (existing != null) {
                return new ProductSnapshot(existing, readStock(productId));
            }
            return loadDetailFromDatabase(productId, false);
        } finally {
            rebuildingDetails.remove(productId);
        }
    }

    private ProductSnapshot loadDetailFromDatabase(Long productId, boolean populateCache) {
        Product product = productMapper.selectById(productId);
        if (!isOnSale(product)) {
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

    private ProductStockCache loadStockWithLock(Long productId) {
        if (!rebuildingStocks.add(productId)) {
            ProductStockCache existing = readStock(productId);
            if (existing != null) {
                return existing;
            }
            return loadStockFromDatabase(productId, false);
        }
        try {
            RLock lock = redissonClient.getLock(stockLockKey(productId));
            boolean locked = false;
            try {
                locked = lock.tryLock(LOCK_WAIT_MILLIS, TimeUnit.MILLISECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                log.warn("商品库存缓存重建加锁被中断，productId={}", productId, e);
            } catch (Exception e) {
                log.warn("商品库存缓存重建加锁失败，productId={}", productId, e);
            }
            if (locked) {
                try {
                    ProductStockCache existing = readStock(productId);
                    if (existing != null) {
                        return existing;
                    }
                    return loadStockFromDatabase(productId, true);
                } finally {
                    unlockQuietly(lock, "库存", productId);
                }
            }
            ProductStockCache existing = readStock(productId);
            if (existing != null) {
                return existing;
            }
            return loadStockFromDatabase(productId, false);
        } finally {
            rebuildingStocks.remove(productId);
        }
    }

    private ProductStockCache loadStockFromDatabase(Long productId, boolean populateCache) {
        Product product = productMapper.selectById(productId);
        if (!isOnSale(product)) {
            return null;
        }
        ProductStockCache stock = toStockCache(product);
        if (populateCache) {
            writeCache(stockKey(productId), stock, STOCK_TTL);
        }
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

    private void unlockQuietly(RLock lock, String cacheType, Long productId) {
        try {
            if (lock.isHeldByCurrentThread()) {
                lock.unlock();
            }
        } catch (Exception e) {
            log.warn("商品{}缓存重建锁释放失败，productId={}", cacheType, productId, e);
        }
    }

    private void deleteQuietly(String key) {
        try {
            redisTemplate.delete(key);
        } catch (Exception e) {
            log.warn("删除商品缓存失败，key={}", key, e);
        }
    }

    private String detailKey(Long productId) {
        return DETAIL_KEY_PREFIX + productId;
    }

    private String detailLockKey(Long productId) {
        return DETAIL_LOCK_PREFIX + productId;
    }

    private String stockLockKey(Long productId) {
        return STOCK_LOCK_PREFIX + productId;
    }

    private String stockKey(Long productId) {
        return STOCK_KEY_PREFIX + productId;
    }

    private record ProductSnapshot(ProductDetailCache detail, ProductStockCache stock) {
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
