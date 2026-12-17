/*
 * 职责：分类商品列表缓存，负责逻辑过期判断、旧值返回、冷启动回填与 Redisson 异步重建。
 * 所属层：service（缓存组件）
 * 被谁调用：ProductService 的前台分类商品分页查询、商品/订单写路径缓存失效
 * 依赖：StringRedisTemplate、ObjectMapper、RedissonClient、ProductMapper、ProductCategoryMapper、有界异步执行器
 */

package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductVO;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.beans.BeanUtils;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executor;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;

/**
 * 分类商品列表缓存。
 *
 * <p>每个分类缓存一份完整上架商品数组，Key 为 yuedong:product:category:{categoryId}。
 * 逻辑过期后立即返回旧值并异步重建；Redisson 分布式锁保证多 JVM 下只有一个线程回源 MySQL。</p>
 *
 * <p>关键约束：缓存只用于前台分类商品列表展示，不参与下单价格校验和库存扣减；
 * MySQL 始终是权威数据源。</p>
 */
@Service
@Slf4j
public class ProductListCacheService {

    private static final String CATEGORY_KEY_PREFIX = "yuedong:product:category:";
    private static final String LOCK_KEY_PREFIX = "yuedong:lock:product:category:";
    private static final Duration PHYSICAL_TTL = Duration.ofMinutes(5);
    private static final long EMPTY_CATEGORY_LOGICAL_TTL_SECONDS = 10;

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final RedissonClient redissonClient;
    private final ProductMapper productMapper;
    private final ProductCategoryMapper categoryMapper;
    private final Executor cacheRebuildExecutor;

    /**
     * 本 JVM 内避免同一分类重复提交异步任务；跨 JVM 由 Redisson 锁保证只有一个重建任务执行。
     */
    private static final int MAX_CACHED_PRODUCTS = 500;
    private final Cache<Long, Boolean> pagedCategories = Caffeine.newBuilder()
            .maximumSize(1_000).expireAfterWrite(Duration.ofMinutes(1)).build();
    private final SingleFlight<List<ProductVO>> coldLoads = new SingleFlight<>();
    private final Set<Long> rebuildingCategories = ConcurrentHashMap.newKeySet();
    /** 分类商品列表本地缓存（TTL 5 秒，减少逻辑过期缓存的高频 JSON 反序列化开销）。 */
    private final Cache<Long, List<ProductVO>> localListCache = Caffeine.newBuilder()
            .maximumSize(200)
            .expireAfterWrite(Duration.ofSeconds(5))
            .build();

    public ProductListCacheService(
            StringRedisTemplate redisTemplate,
            ObjectMapper objectMapper,
            RedissonClient redissonClient,
            ProductMapper productMapper,
            ProductCategoryMapper categoryMapper,
            @Qualifier("cacheRebuildExecutor") Executor cacheRebuildExecutor) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
        this.redissonClient = redissonClient;
        this.productMapper = productMapper;
        this.categoryMapper = categoryMapper;
        this.cacheRebuildExecutor = cacheRebuildExecutor;
    }

    /**
     * 获取分类下全部上架商品。
     *
     * <p>新鲜缓存直接返回；逻辑过期时返回旧值并异步重建；缓存不存在时同步回源 MySQL 并回填，
     * 避免冷启动时当前请求和异步任务重复查询数据库。</p>
     */
    // 超过缓存上限返回 null，调用方走数据库分页，空列表仍表示空分类。
    public List<ProductVO> getCategoryProducts(Long categoryId) {
        if (pagedCategories.getIfPresent(categoryId) != null) return null;
        List<ProductVO> local = localListCache.getIfPresent(categoryId);
        if (local != null) {
            return local;
        }
        String key = categoryKey(categoryId);
        CategoryProductCache cache = readCache(key);
        if (cache == null) {
            return coldLoads.load(categoryId, () -> {
                List<ProductVO> products = loadFromDatabase(categoryId);
                if (products == null) return null;
                writeCache(categoryId, products);
                List<ProductVO> snapshot = List.copyOf(products);
                localListCache.put(categoryId, snapshot);
                return snapshot;
            });
        }
        if (cache.getExpireAt() > System.currentTimeMillis()) {
            List<ProductVO> snapshot = cache.getData() == null ? List.of() : List.copyOf(cache.getData());
            localListCache.put(categoryId, snapshot);
            return snapshot;
        }

        triggerAsyncRebuild(categoryId);
        List<ProductVO> stale = cache.getData() == null ? List.of() : List.copyOf(cache.getData());
        localListCache.put(categoryId, stale);
        return stale;
    }

    /**
     * 删除分类商品缓存；商品新增、编辑、上下架、换分类或订单库存变化后在事务提交后调用。
     */
    public void evictCategory(Long categoryId) {
        pagedCategories.invalidate(categoryId);
        localListCache.invalidate(categoryId);
        deleteQuietly(categoryKey(categoryId));
    }

    /**
     * 异步重建分类商品缓存；包内可见以便单元测试直接验证 Redisson 锁行为。
     */
    void rebuildCategory(Long categoryId) {
        String lockKey = lockKey(categoryId);
        RLock lock = redissonClient.getLock(lockKey);
        boolean locked;
        try {
            // 不等待，未获取到锁说明其他 JVM 正在重建
            locked = lock.tryLock(0, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("分类商品缓存重建加锁被中断，categoryId={}", categoryId, e);
            return;
        } catch (Exception e) {
            log.warn("分类商品缓存重建加锁失败，categoryId={}", categoryId, e);
            return;
        }
        if (!locked) {
            return;
        }

        try {
            // 双重检查，避免等待期间其他线程已经完成重建
            CategoryProductCache existing = readCache(categoryKey(categoryId));
            if (existing != null && existing.getExpireAt() > System.currentTimeMillis()) {
                return;
            }
            List<ProductVO> products = loadFromDatabase(categoryId);
            if (products == null) return;
            writeCache(categoryId, products);
            localListCache.put(categoryId, List.copyOf(products));
        } catch (Exception e) {
            log.warn("分类商品缓存异步重建失败，categoryId={}", categoryId, e);
        } finally {
            try {
                if (lock.isHeldByCurrentThread()) {
                    lock.unlock();
                }
            } catch (Exception e) {
                log.warn("分类商品缓存重建锁释放失败，categoryId={}", categoryId, e);
            }
        }
    }

    private void triggerAsyncRebuild(Long categoryId) {
        if (!rebuildingCategories.add(categoryId)) {
            return;
        }
        try {
            cacheRebuildExecutor.execute(() -> {
                try {
                    rebuildCategory(categoryId);
                } finally {
                    rebuildingCategories.remove(categoryId);
                }
            });
        } catch (RuntimeException e) {
            rebuildingCategories.remove(categoryId);
            log.warn("分类商品缓存重建任务提交失败，categoryId={}", categoryId, e);
        }
    }

    private CategoryProductCache readCache(String key) {
        String json;
        try {
            json = redisTemplate.opsForValue().get(key);
        } catch (Exception e) {
            log.warn("读取分类商品缓存失败，回源 MySQL，key={}", key, e);
            return null;
        }
        if (json == null) {
            return null;
        }
        try {
            return objectMapper.readValue(json, CategoryProductCache.class);
        } catch (Exception e) {
            log.warn("分类商品缓存内容损坏，删除后回源 MySQL，key={}", key, e);
            deleteQuietly(key);
            return null;
        }
    }

    private void writeCache(Long categoryId, List<ProductVO> products) {
        long logicalTtl = products.isEmpty()
                ? EMPTY_CATEGORY_LOGICAL_TTL_SECONDS
                : ThreadLocalRandom.current().nextLong(45, 76);
        CategoryProductCache cache = new CategoryProductCache(
                System.currentTimeMillis() + logicalTtl * 1_000,
                products);
        try {
            redisTemplate.opsForValue().set(
                    categoryKey(categoryId),
                    objectMapper.writeValueAsString(cache),
                    PHYSICAL_TTL);
        } catch (Exception e) {
            log.warn("写入分类商品缓存失败，categoryId={}", categoryId, e);
        }
    }

    private List<ProductVO> loadFromDatabase(Long categoryId) {
        List<Product> products = productMapper.selectList(new LambdaQueryWrapper<Product>()
                .eq(Product::getCategoryId, categoryId)
                .eq(Product::getStatus, 1)
                .select(Product.class, column -> !"detail".equals(column.getProperty()))
                .orderByDesc(Product::getCreateTime, Product::getId)
                .last("LIMIT " + (MAX_CACHED_PRODUCTS + 1)));
        if (products.size() > MAX_CACHED_PRODUCTS) {
            pagedCategories.put(categoryId, true);
            localListCache.invalidate(categoryId);
            deleteQuietly(categoryKey(categoryId));
            return null;
        }
        ProductCategory category = categoryMapper.selectById(categoryId);
        String categoryName = category == null ? null : category.getName();
        return products.stream().map(product -> {
            ProductVO vo = new ProductVO();
            BeanUtils.copyProperties(product, vo, "detail");
            vo.setCategoryName(categoryName);
            return vo;
        }).toList();
    }

    private void deleteQuietly(String key) {
        try {
            redisTemplate.delete(key);
        } catch (Exception e) {
            log.warn("删除分类商品缓存失败，key={}", key, e);
        }
    }

    private String categoryKey(Long categoryId) {
        return CATEGORY_KEY_PREFIX + categoryId;
    }

    private String lockKey(Long categoryId) {
        return LOCK_KEY_PREFIX + categoryId;
    }

    /**
     * 分类商品缓存值；expireAt 为逻辑过期时间，data 为完整商品数组。
     */
    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class CategoryProductCache {
        private long expireAt;
        private List<ProductVO> data;
    }
}
