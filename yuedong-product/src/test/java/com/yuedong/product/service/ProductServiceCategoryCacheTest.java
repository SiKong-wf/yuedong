/*
 * 职责：验证启用商品分类列表的 Redis 缓存命中、回源、异常降级与回填行为。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟 Mapper 与 StringRedisTemplate，真实 ObjectMapper 负责 JSON 序列化
 */

package com.yuedong.product.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.mapper.ProductCategoryMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.Spy;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import java.time.Duration;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 分类缓存单元测试。
 *
 * <p>缓存 Key 固定为 yuedong:product:categories:enabled，TTL 为 30 分钟；
 * Redis 不可用或缓存内容损坏时，分类接口仍必须从 MySQL 返回数据。</p>
 */
@ExtendWith(MockitoExtension.class)
class ProductServiceCategoryCacheTest {

    private static final String CACHE_KEY = "yuedong:product:categories:enabled";
    private static final Duration CACHE_TTL = Duration.ofMinutes(30);

    @Mock
    private ProductCategoryMapper categoryMapper;

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @Spy
    private ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());

    @InjectMocks
    private ProductService productService;

    private List<ProductCategory> categories;

    @BeforeEach
    void setUp() {
        categories = List.of(category(1L, "跑步装备", 1), category(2L, "骑行装备", 2));
    }

    @Test
    void cacheHitShouldReturnCachedCategoriesWithoutDatabaseQuery() throws Exception {
        String cachedJson = objectMapper.writeValueAsString(categories);
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(cachedJson);

        List<ProductCategory> result = productService.categories();

        assertEquals(categories, result);
        verify(categoryMapper, never()).selectList(any());
        verify(valueOperations, never()).set(anyString(), anyString(), any(Duration.class));
    }

    @Test
    void cacheMissShouldLoadDatabaseAndPopulateRedis() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn(null);
        when(categoryMapper.selectList(any())).thenReturn(categories);

        List<ProductCategory> result = productService.categories();

        assertEquals(categories, result);
        verify(valueOperations).set(eq(CACHE_KEY), anyString(), eq(CACHE_TTL));
    }

    @Test
    void redisReadFailureShouldFallBackToDatabase() {
        lenient().when(redisTemplate.opsForValue())
                .thenThrow(new IllegalStateException("Redis unavailable"));
        when(categoryMapper.selectList(any())).thenReturn(categories);

        List<ProductCategory> result = productService.categories();

        assertEquals(categories, result);
        verify(categoryMapper).selectList(any());
    }

    @Test
    void invalidCachedJsonShouldBeDeletedAndReloaded() {
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(valueOperations.get(CACHE_KEY)).thenReturn("{invalid-json");
        when(categoryMapper.selectList(any())).thenReturn(categories);

        List<ProductCategory> result = productService.categories();

        assertEquals(categories, result);
        verify(redisTemplate).delete(CACHE_KEY);
        verify(valueOperations).set(eq(CACHE_KEY), anyString(), eq(CACHE_TTL));
    }

    @Test
    void redisWriteFailureShouldNotBreakCategoryResponse() {
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(valueOperations.get(CACHE_KEY)).thenReturn(null);
        when(categoryMapper.selectList(any())).thenReturn(categories);
        lenient().doThrow(new IllegalStateException("Redis unavailable"))
                .when(valueOperations).set(eq(CACHE_KEY), anyString(), eq(CACHE_TTL));

        List<ProductCategory> result = productService.categories();

        assertEquals(categories, result);
        verify(categoryMapper).selectList(any());
    }

    @Test
    void evictShouldDeleteCategoryCacheKey() {
        productService.evictCategoryCache();

        verify(redisTemplate).delete(CACHE_KEY);
    }

    @Test
    void evictFailureShouldNotThrow() {
        when(redisTemplate.delete(CACHE_KEY)).thenThrow(new IllegalStateException("Redis unavailable"));

        assertDoesNotThrow(productService::evictCategoryCache);
    }

    private ProductCategory category(Long id, String name, int sort) {
        ProductCategory category = new ProductCategory();
        category.setId(id);
        category.setName(name);
        category.setSort(sort);
        category.setStatus(1);
        return category;
    }
}
