/*
 * 职责：验证商品详情与库存两级缓存的命中、布隆/空值防穿透、Pub/Sub 广播失效、无锁库存回源、TTL 降级与并发重建。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟 Redis、Redisson、Mapper 与 ProductBloomFilterService，真实 ObjectMapper 负责 JSON 转换
 */

package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.yuedong.common.exception.BizException;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductDetailVO;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import java.time.Duration;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class ProductCacheServiceTest {

    private static final Long PRODUCT_ID = 1001L;
    private static final String DETAIL_KEY = "yuedong:product:detail:1001";
    private static final String STOCK_KEY = "yuedong:product:stock:1001";
    private static final String DETAIL_LOCK_KEY = "yuedong:lock:product:detail:1001";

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
    private ProductBloomFilterService productBloomFilterService;

    private final ObjectMapper objectMapper = new ObjectMapper();

    private ProductCacheService cacheService;

    @BeforeEach
    void setUp() {
        lenient().when(productBloomFilterService.mightContain(any())).thenReturn(true);
        cacheService = new ProductCacheService(
                redisTemplate, objectMapper, redissonClient, productMapper, categoryMapper,
                productBloomFilterService);
    }

    @Test
    void invalidDetailJsonShouldBeDeletedAndReloaded() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn("{invalid-json").thenReturn(null);
        when(productMapper.selectById(PRODUCT_ID)).thenReturn(product());
        when(categoryMapper.selectById(1L)).thenReturn(category());
        stubDetailLockAcquired();

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", result.getName());
        verify(redisTemplate).delete(DETAIL_KEY);
        verify(valueOperations).set(eq(DETAIL_KEY), anyString(), any(Duration.class));
    }

    @Test
    void redisReadFailureShouldFallBackToDatabase() throws Exception {
        when(redisTemplate.opsForValue()).thenThrow(new IllegalStateException("Redis unavailable"));
        when(productMapper.selectById(PRODUCT_ID)).thenReturn(product());
        when(categoryMapper.selectById(1L)).thenReturn(category());
        stubDetailLockAcquired();

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", result.getName());
        assertEquals(12, result.getStock());
        verify(productMapper).selectById(PRODUCT_ID);
    }

    @Test
    void redisWriteFailureShouldNotBreakDetailResponse() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(null);
        when(productMapper.selectById(PRODUCT_ID)).thenReturn(product());
        when(categoryMapper.selectById(1L)).thenReturn(category());
        stubDetailLockAcquired();
        doThrow(new IllegalStateException("Redis unavailable"))
                .when(valueOperations).set(eq(DETAIL_KEY), anyString(), any(Duration.class));
        doThrow(new IllegalStateException("Redis unavailable"))
                .when(valueOperations).set(eq(STOCK_KEY), anyString(), any(Duration.class));

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", result.getName());
        assertEquals(12, result.getStock());
    }

    @Test
    void missingOrDownProductShouldCacheNullSentinelForSixtySeconds() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(null);
        when(productMapper.selectById(PRODUCT_ID)).thenReturn(null);
        stubDetailLockAcquired();

        assertThrows(BizException.class, () -> cacheService.getDetail(PRODUCT_ID));

        verify(valueOperations).set(
                eq(DETAIL_KEY),
                eq(ProductCacheService.DETAIL_NULL_SENTINEL),
                eq(ProductCacheService.DETAIL_NULL_TTL));
    }

    @Test
    void bloomFilterRejectShouldThrowWithoutTouchingRedisOrDatabase() {
        when(productBloomFilterService.mightContain(PRODUCT_ID)).thenReturn(false);

        assertThrows(BizException.class, () -> cacheService.getDetail(PRODUCT_ID));

        verify(redisTemplate, never()).opsForValue();
        verify(redissonClient, never()).getLock(anyString());
        verify(productMapper, never()).selectById(any());
    }

    @Test
    void nullSentinelHitShouldThrowWithoutLockOrDatabase() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(ProductCacheService.DETAIL_NULL_SENTINEL);

        assertThrows(BizException.class, () -> cacheService.getDetail(PRODUCT_ID));

        verify(redissonClient, never()).getLock(anyString());
        verify(productMapper, never()).selectById(any());
    }

    @Test
    void l1DetailHitShouldSkipBloomFilter() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(stockJson());

        cacheService.getDetail(PRODUCT_ID);
        ProductDetailVO second = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", second.getName());
        verify(productBloomFilterService, times(1)).mightContain(PRODUCT_ID);
    }

    @Test
    void lockFailureShouldFallBackToDatabaseWithoutWritingCache() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(null);
        when(productMapper.selectById(PRODUCT_ID)).thenReturn(product());
        when(categoryMapper.selectById(1L)).thenReturn(category());
        when(redissonClient.getLock(DETAIL_LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(50, TimeUnit.MILLISECONDS)).thenReturn(false);

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", result.getName());
        verify(valueOperations, never()).set(anyString(), anyString(), any(Duration.class));
        verify(lock, never()).unlock();
    }

    @Test
    void evictFailureShouldNotThrow() {
        when(redisTemplate.delete(DETAIL_KEY)).thenThrow(new IllegalStateException("Redis unavailable"));

        assertDoesNotThrow(() -> cacheService.evictAll(PRODUCT_ID));

        verify(redisTemplate).delete(STOCK_KEY);
    }

    @Test
    void evictAllShouldDeleteDetailAndStockKeys() {
        cacheService.evictAll(PRODUCT_ID);

        InOrder order = inOrder(redisTemplate);
        order.verify(redisTemplate).delete(DETAIL_KEY);
        order.verify(redisTemplate).convertAndSend(
                ProductCacheService.DETAIL_EVICT_CHANNEL,
                cacheService.currentNodeId() + ":" + PRODUCT_ID);
        order.verify(redisTemplate).delete(STOCK_KEY);
    }

    @Test
    void pubSubFailureShouldNotBreakEvictAll() {
        doThrow(new IllegalStateException("Redis pubsub unavailable"))
                .when(redisTemplate).convertAndSend(anyString(), anyString());

        assertDoesNotThrow(() -> cacheService.evictAll(PRODUCT_ID));

        verify(redisTemplate).delete(DETAIL_KEY);
        verify(redisTemplate).delete(STOCK_KEY);
    }

    @Test
    void remoteEvictMessageShouldInvalidateLocalDetailCacheImmediately() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(stockJson());

        cacheService.getDetail(PRODUCT_ID);
        cacheService.handleDetailEvictMessage("otherNode:" + PRODUCT_ID);
        cacheService.getDetail(PRODUCT_ID);

        verify(valueOperations, times(2)).get(DETAIL_KEY);
        verify(productBloomFilterService, times(2)).mightContain(PRODUCT_ID);
    }

    @Test
    void selfOriginEvictMessageShouldBeIgnored() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(stockJson());

        cacheService.getDetail(PRODUCT_ID);
        cacheService.handleDetailEvictMessage(cacheService.currentNodeId() + ":" + PRODUCT_ID);
        cacheService.getDetail(PRODUCT_ID);

        verify(valueOperations, times(1)).get(DETAIL_KEY);
        verify(productBloomFilterService, times(1)).mightContain(PRODUCT_ID);
    }

    @Test
    void plainProductIdAndInvalidBroadcastShouldBeHandledSafely() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(stockJson());

        cacheService.getDetail(PRODUCT_ID);
        assertDoesNotThrow(() -> cacheService.handleDetailEvictMessage(""));
        assertDoesNotThrow(() -> cacheService.handleDetailEvictMessage("otherNode:not-a-number"));
        cacheService.handleDetailEvictMessage(String.valueOf(PRODUCT_ID));
        cacheService.getDetail(PRODUCT_ID);

        verify(valueOperations, times(2)).get(DETAIL_KEY);
    }

    @Test
    void stockRebuildShouldSkipDatabaseWhenCacheAppearsInsideSingleFlight() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(null, stockJson());

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals(12, result.getStock());
        verify(redissonClient, never()).getLock(anyString());
        verify(productMapper, never()).selectStockSnapshotById(PRODUCT_ID);
        verify(productMapper, never()).selectById(PRODUCT_ID);
    }

    @Test
    void detailRebuildShouldSkipDatabaseWhenCacheAppearsAfterLockAcquisition() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(null, detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(stockJson());
        when(redissonClient.getLock(DETAIL_LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(50, TimeUnit.MILLISECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", result.getName());
        verify(productMapper, never()).selectById(PRODUCT_ID);
        verify(lock).unlock();
    }

    @Test
    void stockMissShouldLoadOnlyLightweightStockWithoutDistributedLock() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(null);
        when(productMapper.selectStockSnapshotById(PRODUCT_ID)).thenReturn(product());

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals(12, result.getStock());
        assertEquals(8, result.getSold());
        verify(redissonClient, never()).getLock(anyString());
        verify(productMapper).selectStockSnapshotById(PRODUCT_ID);
        verify(productMapper, never()).selectById(PRODUCT_ID);
        verify(valueOperations).set(eq(STOCK_KEY), anyString(), eq(Duration.ofSeconds(5)));
        verify(categoryMapper, never()).selectById(1L);
    }

    @Test
    void concurrentStockMissShouldShareOneLightweightDatabaseQuery() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        int callers = 12;
        var readers = new java.util.concurrent.CountDownLatch(callers + 1);
        when(valueOperations.get(STOCK_KEY)).thenAnswer(inv -> {
            readers.countDown();
            return null;
        });
        when(productMapper.selectStockSnapshotById(PRODUCT_ID)).thenAnswer(inv -> {
            assertTrue(readers.await(5, TimeUnit.SECONDS));
            return product();
        });
        var pool = java.util.concurrent.Executors.newFixedThreadPool(callers);
        try {
            var results = java.util.stream.IntStream.range(0, callers)
                    .mapToObj(i -> pool.submit(() -> cacheService.getDetail(PRODUCT_ID))).toList();
            for (var result : results) {
                assertEquals(12, result.get(10, TimeUnit.SECONDS).getStock());
            }
            verify(productMapper, times(1)).selectStockSnapshotById(PRODUCT_ID);
            verify(redissonClient, never()).getLock(anyString());
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void detailMissShouldLoadDatabaseAndPopulateDetailAndStockCaches() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(null);
        when(productMapper.selectById(PRODUCT_ID)).thenReturn(product());
        when(categoryMapper.selectById(1L)).thenReturn(category());
        when(redissonClient.getLock(DETAIL_LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(50, TimeUnit.MILLISECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals("轻量跑鞋", result.getName());
        assertEquals(12, result.getStock());
        assertEquals(8, result.getSold());
        ArgumentCaptor<Duration> detailTtl = ArgumentCaptor.forClass(Duration.class);
        verify(valueOperations).set(eq(DETAIL_KEY), anyString(), detailTtl.capture());
        assertTrue(detailTtl.getValue().compareTo(Duration.ofMinutes(30)) >= 0);
        assertTrue(detailTtl.getValue().compareTo(Duration.ofMinutes(35)) <= 0);
        verify(valueOperations).set(eq(STOCK_KEY), anyString(), eq(Duration.ofSeconds(5)));
        verify(productMapper).selectById(PRODUCT_ID);
    }

    @Test
    void cacheHitShouldMergeDetailAndStockWithoutDatabaseQuery() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(DETAIL_KEY)).thenReturn(detailJson());
        when(valueOperations.get(STOCK_KEY)).thenReturn(stockJson());

        ProductDetailVO result = cacheService.getDetail(PRODUCT_ID);

        assertEquals(PRODUCT_ID, result.getId());
        assertEquals("跑步装备", result.getCategoryName());
        assertEquals("轻量跑鞋", result.getName());
        assertEquals(19900, result.getPrice());
        assertEquals("https://cdn.example.com/shoe.png", result.getCoverUrl());
        assertEquals("商品详情", result.getDetail());
        assertEquals(1, result.getStatus());
        assertEquals(12, result.getStock());
        assertEquals(8, result.getSold());
        verify(productMapper, never()).selectById(PRODUCT_ID);
        verify(categoryMapper, never()).selectById(1L);
    }

    @Test
    void coldReadsShareOneDatabaseQuery() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(categoryMapper.selectById(1L)).thenReturn(category());
        stubDetailLockAcquired();
        int callers = 12;
        var readers = new java.util.concurrent.CountDownLatch(callers + 1);
        when(valueOperations.get(DETAIL_KEY)).thenAnswer(inv -> {
            readers.countDown();
            return null;
        });
        when(productMapper.selectById(PRODUCT_ID)).thenAnswer(inv -> {
            org.junit.jupiter.api.Assertions.assertTrue(readers.await(5, TimeUnit.SECONDS));
            return product();
        });
        var pool = java.util.concurrent.Executors.newFixedThreadPool(callers);
        try {
            var results = java.util.stream.IntStream.range(0, callers)
                    .mapToObj(i -> pool.submit(() -> cacheService.getDetail(PRODUCT_ID))).toList();
            for (var result : results) assertEquals(12, result.get(10, TimeUnit.SECONDS).getStock());
            verify(productMapper).selectById(PRODUCT_ID);
        } finally {
            pool.shutdownNow();
        }
    }

    private void stubDetailLockAcquired() throws Exception {
        when(redissonClient.getLock(DETAIL_LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(50, TimeUnit.MILLISECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);
    }

    private Product product() {
        Product product = new Product();
        product.setId(PRODUCT_ID);
        product.setCategoryId(1L);
        product.setName("轻量跑鞋");
        product.setPrice(19900);
        product.setStock(12);
        product.setSold(8);
        product.setCoverUrl("https://cdn.example.com/shoe.png");
        product.setDetail("商品详情");
        product.setStatus(1);
        return product;
    }

    private ProductCategory category() {
        ProductCategory category = new ProductCategory();
        category.setId(1L);
        category.setName("跑步装备");
        category.setSort(1);
        category.setStatus(1);
        return category;
    }

    private String detailJson() {
        return "{\"id\":1001,\"categoryId\":1,\"categoryName\":\"跑步装备\","
                + "\"name\":\"轻量跑鞋\",\"price\":19900,"
                + "\"coverUrl\":\"https://cdn.example.com/shoe.png\","
                + "\"detail\":\"商品详情\",\"status\":1}";
    }

    private String stockJson() {
        return "{\"stock\":12,\"sold\":8}";
    }
}
