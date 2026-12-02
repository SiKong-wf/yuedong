/*
 * 职责：验证商品详情接口委托给详情/库存合并缓存服务，不再直接查商品表。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟 ProductCacheService 与 MyBatis Mapper
 */

package com.yuedong.product.service;

import com.yuedong.product.domain.vo.ProductDetailVO;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 商品详情缓存接入测试。
 */
@ExtendWith(MockitoExtension.class)
class ProductServiceDetailCacheTest {

    @Mock
    private ProductMapper productMapper;

    @Mock
    private ProductCategoryMapper categoryMapper;

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ProductListCacheService productListCacheService;

    @Mock
    private ProductCacheService productCacheService;

    @Mock
    private CacheEvictionSupport cacheEvictionSupport;

    @InjectMocks
    private ProductService productService;

    @BeforeEach
    void setUp() {
        ReflectionTestUtils.setField(productService, "baseMapper", productMapper);
    }

    @Test
    void detailShouldDelegateToMergedCacheService() {
        ProductDetailVO expected = new ProductDetailVO();
        expected.setId(1001L);
        expected.setName("轻量跑鞋");
        expected.setStock(12);
        when(productCacheService.getDetail(1001L)).thenReturn(expected);

        ProductDetailVO result = productService.detail(1001L);

        assertSame(expected, result);
        verify(productCacheService).getDetail(1001L);
        verify(productMapper, never()).selectById(1001L);
        verify(categoryMapper, never()).selectList(any());
    }
}
