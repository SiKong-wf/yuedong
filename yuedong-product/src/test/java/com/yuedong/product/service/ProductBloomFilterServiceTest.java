/*
 * 职责：验证商品 ID 分布式布隆过滤器的拦截、异常降级、冷启动预热、每周双版本重建与增量双写行为。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟 RedissonClient、StringRedisTemplate 与 ProductMapper
 */

package com.yuedong.product.service;

import com.yuedong.product.mapper.ProductMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.redisson.api.RBloomFilter;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 商品布隆过滤器单元测试。
 */
@ExtendWith(MockitoExtension.class)
class ProductBloomFilterServiceTest {

    @Mock
    private RedissonClient redissonClient;

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @Mock
    private ProductMapper productMapper;

    @Mock
    private RLock lock;

    @Mock
    private RBloomFilter<Long> bloomFilter;

    @Mock
    private RBloomFilter<Long> oldBloomFilter;

    private ProductBloomFilterService bloomFilterService;

    @BeforeEach
    void setUp() {
        bloomFilterService = new ProductBloomFilterService(
                redissonClient, redisTemplate, productMapper, Runnable::run,
                true, 100_000L, 0.01, 0L);
    }

    @AfterEach
    void tearDown() {
        bloomFilterService.shutdown();
    }

    @Test
    void nonPositiveIdShouldBeRejectedWithoutTouchingRedis() {
        assertFalse(bloomFilterService.mightContain(null));
        assertFalse(bloomFilterService.mightContain(0L));
        assertFalse(bloomFilterService.mightContain(-5L));
        verify(redisTemplate, never()).opsForValue();
        verify(redissonClient, never()).getBloomFilter(anyString());
    }

    @Test
    void disabledBloomFilterShouldFailOpenForPositiveIds() {
        ProductBloomFilterService disabled = new ProductBloomFilterService(
                redissonClient, redisTemplate, productMapper, Runnable::run,
                false, 100_000L, 0.01, 0L);
        try {
            assertTrue(disabled.mightContain(1001L));
            verify(redisTemplate, never()).opsForValue();
        } finally {
            disabled.shutdown();
        }
    }

    @Test
    void missingActivePointerShouldFailOpenBeforeWarmupCompletes() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(ProductBloomFilterService.ACTIVE_POINTER_KEY)).thenReturn(null);

        assertTrue(bloomFilterService.mightContain(1001L));
        verify(redissonClient, never()).getBloomFilter(anyString());
    }

    @Test
    void redisFailureShouldFailOpenAndNeverBlockValidTraffic() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(ProductBloomFilterService.ACTIVE_POINTER_KEY))
                .thenReturn("yuedong:bloom:product:id:v1");
        when(redissonClient.<Long>getBloomFilter("yuedong:bloom:product:id:v1")).thenReturn(bloomFilter);
        when(bloomFilter.contains(1001L)).thenThrow(new IllegalStateException("Redis unavailable"));

        assertTrue(bloomFilterService.mightContain(1001L));
    }

    @Test
    void warmupShouldScanOnSaleIdsAndActivateFilter() throws Exception {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(ProductBloomFilterService.ACTIVE_POINTER_KEY)).thenReturn(null);
        when(redissonClient.getLock(ProductBloomFilterService.INIT_LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(0, TimeUnit.MILLISECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);
        when(redissonClient.<Long>getBloomFilter(anyString())).thenReturn(bloomFilter);
        when(productMapper.selectOnSaleIdsAfter(0L, 1_000)).thenReturn(List.of(1001L, 1002L));
        when(productMapper.selectOnSaleIdsAfter(1002L, 1_000)).thenReturn(List.of());

        bloomFilterService.warmupIfNeeded();

        verify(bloomFilter).tryInit(100_000L, 0.01);
        verify(bloomFilter).add(List.of(1001L, 1002L));
        verify(valueOperations).set(eq(ProductBloomFilterService.ACTIVE_POINTER_KEY), anyString());
        verify(redisTemplate).delete(ProductBloomFilterService.BUILDING_POINTER_KEY);
        verify(lock).unlock();

        when(bloomFilter.contains(9999L)).thenReturn(false);
        assertFalse(bloomFilterService.mightContain(9999L));
    }

    @Test
    void rebuildWeeklyShouldBuildNewVersionCatchTailSwitchPointerAndDeleteOldFilter() throws Exception {
        String oldFilterName = "yuedong:bloom:product:id:v1";
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(ProductBloomFilterService.ACTIVE_POINTER_KEY)).thenReturn(oldFilterName);
        when(redissonClient.getLock(ProductBloomFilterService.REBUILD_LOCK_KEY)).thenReturn(lock);
        when(lock.tryLock(0, TimeUnit.MILLISECONDS)).thenReturn(true);
        when(lock.isHeldByCurrentThread()).thenReturn(true);
        when(redissonClient.<Long>getBloomFilter(anyString())).thenAnswer(inv -> {
            String name = inv.getArgument(0);
            return oldFilterName.equals(name) ? oldBloomFilter : bloomFilter;
        });
        when(productMapper.selectOnSaleIdsAfter(0L, 1_000)).thenReturn(List.of(1001L, 1002L));
        when(productMapper.selectOnSaleIdsAfter(1002L, 1_000)).thenReturn(List.of(1003L));

        bloomFilterService.rebuildWeekly();

        verify(bloomFilter).tryInit(100_000L, 0.01);
        verify(bloomFilter).add(List.of(1001L, 1002L));
        verify(bloomFilter).add(List.of(1003L));
        verify(valueOperations).set(eq(ProductBloomFilterService.BUILDING_POINTER_KEY), anyString(), any(Duration.class));
        ArgumentCaptor<String> activeCaptor = ArgumentCaptor.forClass(String.class);
        verify(valueOperations).set(eq(ProductBloomFilterService.ACTIVE_POINTER_KEY), activeCaptor.capture());
        assertNotEquals(oldFilterName, activeCaptor.getValue());
        verify(oldBloomFilter).delete();
        verify(redisTemplate).delete(ProductBloomFilterService.BUILDING_POINTER_KEY);
        verify(lock).unlock();
    }

    @Test
    void addShouldWriteToBothActiveAndBuildingFiltersDuringRebuildWindow() {
        String activeName = "yuedong:bloom:product:id:v1";
        String buildingName = "yuedong:bloom:product:id:v2";
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(ProductBloomFilterService.ACTIVE_POINTER_KEY)).thenReturn(activeName);
        when(valueOperations.get(ProductBloomFilterService.BUILDING_POINTER_KEY)).thenReturn(buildingName);
        when(redissonClient.<Long>getBloomFilter(activeName)).thenReturn(oldBloomFilter);
        when(redissonClient.<Long>getBloomFilter(buildingName)).thenReturn(bloomFilter);

        bloomFilterService.add(2001L);

        verify(oldBloomFilter).add(2001L);
        verify(bloomFilter).add(2001L);
    }
}
