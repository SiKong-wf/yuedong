/*
 * 职责：验证分类商品列表缓存的逻辑过期、旧值返回、冷启动回填与 Redisson 重建锁。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟 Redis、Mapper、Redisson 与异步执行器，真实 ObjectMapper 负责 JSON 转换
 */

package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductVO;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 分类商品列表缓存单元测试。
 *
 * <p>Key 固定为 yuedong:product:category:{categoryId}；逻辑过期后立即返回旧值并提交异步重建，
 * Redisson 锁保证多 JVM 下只有一个线程真正回源 MySQL。</p>
 */
@ExtendWith(MockitoExtension.class)
class ProductListCacheServiceTest {

    private static final Long CATEGORY_ID = 1L;
    private static final String CACHE_KEY = "yuedong:product:category:1";
    private static final String LOCK_KEY = "yuedong:lock:product:category:1";

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @Mock
    private RedissonClient redissonClient;

    @Mock
    private RLock lock;

    @Mock
    private ProductMapper productMapper;

    @Mock
    private ProductCategoryMapper categoryMapper;

    @Mock
    private Executor cacheRebuildExecutor;

    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());

    private ProductListCacheService cacheService;

    @org.junit.jupiter.api.BeforeAll
    static void initProductTable() {
        var config = new com.baomidou.mybatisplus.core.MybatisConfiguration();
        var builder = new org.apache.ibatis.builder.MapperBuilderAssistant(config, "product");
        builder.setCurrentNamespace("product");
        com.baomidou.mybatisplus.core.metadata.TableInfoHelper.initTableInfo(builder, Product.class);
    }

    @Test
    void oversizedCategoriesUseDatabasePagination() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(productMapper.selectList(any())).thenReturn(java.util.Collections.nCopies(501, new Product()));
        org.junit.jupiter.api.Assertions.assertNull(cacheService.getCategoryProducts(CATEGORY_ID));
        org.junit.jupiter.api.Assertions.assertNull(cacheService.getCategoryProducts(CATEGORY_ID));
        verify(productMapper).selectList(any());
    }

    @BeforeEach
    void setUp() {
        cacheService = new ProductListCacheService(
                redisTemplate, objectMapper, redissonClient, productMapper, categoryMapper, cacheRebuildExecutor);
    }

    @Test
    void freshCacheShouldReturnDataWithoutDatabaseOrAsyncRebuild() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(cacheJson(System.currentTimeMillis() + 60_000));

        List<ProductVO> result = cacheService.getCategoryProducts(CATEGORY_ID);

        assertEquals(1, result.size());
        assertEquals("轻量缓震跑鞋", result.get(0).getName());
        verify(productMapper, never()).selectList(any());
        verify(cacheRebuildExecutor, never()).execute(any(Runnable.class));
    }

    @Test
    void logicallyExpiredCacheShouldReturnOldValueAndSubmitRebuild() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(cacheJson(System.currentTimeMillis() - 1_000));

        List<ProductVO> result = cacheService.getCategoryProducts(CATEGORY_ID);

        assertEquals("轻量缓震跑鞋", result.get(0).getName());
        verify(cacheRebuildExecutor).execute(any(Runnable.class));
        verify(productMapper, never()).selectList(any());
    }

    @Test
    void coldMissShouldLoadDatabaseAndPopulateCacheSynchronously() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(null);
        stubDatabase();

        List<ProductVO> result = cacheService.getCategoryProducts(CATEGORY_ID);

        assertEquals(1, result.size());
        verify(valueOperations).set(eq(CACHE_KEY), anyString(), eq(Duration.ofMinutes(5)));
        verify(cacheRebuildExecutor, never()).execute(any(Runnable.class));
    }

    @Test
    void invalidCachedJsonShouldBeDeletedAndReloaded() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn("{invalid-json");
        stubDatabase();

        List<ProductVO> result = cacheService.getCategoryProducts(CATEGORY_ID);

        assertEquals(1, result.size());
        verify(redisTemplate).delete(CACHE_KEY);
        verify(valueOperations).set(eq(CACHE_KEY), anyString(), eq(Duration.ofMinutes(5)));
    }

    @Test
    void redisReadFailureShouldFallBackToDatabase() {
        when(redisTemplate.opsForValue()).thenThrow(new IllegalStateException("Redis unavailable"));
        stubDatabase();

        List<ProductVO> result = cacheService.getCategoryProducts(CATEGORY_ID);

        assertEquals(1, result.size());
        verify(productMapper).selectList(any());
    }

    @Test
    void evictShouldDeleteCategoryCacheKey() {
        cacheService.evictCategory(CATEGORY_ID);

        verify(redisTemplate).delete(CACHE_KEY);
    }

    @Test
    void rebuildShouldSkipDatabaseWhenAnotherThreadAlreadyFilledFreshCache() throws Exception {
        when(redissonClient.getLock(LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(0, TimeUnit.SECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(cacheJson(System.currentTimeMillis() + 60_000));

        cacheService.rebuildCategory(CATEGORY_ID);

        verify(productMapper, never()).selectList(any());
        verify(lock).unlock();
    }

    @Test
    void rebuildShouldStopWhenDistributedLockIsNotAcquired() throws Exception {
        when(redissonClient.getLock(LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(0, TimeUnit.SECONDS)).thenReturn(false);

        cacheService.rebuildCategory(CATEGORY_ID);

        verify(productMapper, never()).selectList(any());
        verify(lock, never()).unlock();
    }

    @Test
    void rebuildShouldLoadDatabaseWriteCacheAndReleaseLock() throws Exception {
        when(redissonClient.getLock(LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(0, TimeUnit.SECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(null);
        stubDatabase();

        cacheService.rebuildCategory(CATEGORY_ID);

        verify(valueOperations).set(eq(CACHE_KEY), anyString(), eq(Duration.ofMinutes(5)));
        verify(lock).unlock();
    }

    @Test
    void rebuildFailureShouldReleaseLockWithoutThrowing() throws Exception {
        when(redissonClient.getLock(LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(0, TimeUnit.SECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(null);
        when(productMapper.selectList(any())).thenThrow(new IllegalStateException("MySQL unavailable"));

        assertDoesNotThrow(() -> cacheService.rebuildCategory(CATEGORY_ID));

        verify(lock).unlock();
    }

    private void stubDatabase() {
        Product product = new Product();
        product.setId(1001L);
        product.setCategoryId(CATEGORY_ID);
        product.setName("轻量缓震跑鞋");
        product.setPrice(29900);
        product.setStock(100);
        product.setSold(12);
        product.setCoverUrl("https://cdn.example.com/shoe.png");
        product.setStatus(1);
        when(productMapper.selectList(any())).thenReturn(List.of(product));

        ProductCategory category = new ProductCategory();
        category.setId(CATEGORY_ID);
        category.setName("跑步装备");
        category.setSort(1);
        category.setStatus(1);
        lenient().when(categoryMapper.selectById(CATEGORY_ID)).thenReturn(category);
    }

    private String cacheJson(long expireAt) throws Exception {
        ProductVO vo = new ProductVO();
        vo.setId(1001L);
        vo.setCategoryId(CATEGORY_ID);
        vo.setCategoryName("跑步装备");
        vo.setName("轻量缓震跑鞋");
        vo.setPrice(29900);
        vo.setStock(100);
        vo.setSold(12);
        vo.setCoverUrl("https://cdn.example.com/shoe.png");
        vo.setStatus(1);
        return objectMapper.writeValueAsString(new ProductListCacheService.CategoryProductCache(
                expireAt, List.of(vo)));
    }
}
