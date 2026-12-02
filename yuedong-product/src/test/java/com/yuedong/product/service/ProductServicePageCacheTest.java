/*
 * 职责：验证前台分类商品查询走缓存并在内存分页，关键词和后台查询仍走数据库。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟缓存服务与 MyBatis Mapper
 */

package com.yuedong.product.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.product.domain.dto.ProductPageQuery;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductVO;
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

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 商品分页缓存接入测试。
 */
@ExtendWith(MockitoExtension.class)
class ProductServicePageCacheTest {

    @Mock
    private ProductMapper productMapper;

    @Mock
    private ProductCategoryMapper categoryMapper;

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ProductListCacheService productListCacheService;

    @InjectMocks
    private ProductService productService;

    @BeforeEach
    void setUp() {
        ReflectionTestUtils.setField(productService, "baseMapper", productMapper);
        lenient().when(productMapper.selectPage(any(Page.class), any())).thenAnswer(invocation -> {
            Page<Product> page = invocation.getArgument(0);
            page.setTotal(0);
            page.setRecords(List.of());
            return page;
        });
        lenient().when(categoryMapper.selectList(isNull())).thenReturn(List.of(category(1L, "跑步装备")));
    }

    @Test
    void categoryQueryShouldUseCacheAndPaginateInMemory() {
        when(productListCacheService.getCategoryProducts(1L))
                .thenReturn(List.of(product(1001L, "商品1"), product(1002L, "商品2"), product(1003L, "商品3")));
        ProductPageQuery query = query(1L, null, 2, 2);

        PageDTO<ProductVO> result = productService.pageProducts(query, false);

        assertEquals(3L, result.getTotal());
        assertEquals(2L, result.getPages());
        assertEquals(1, result.getList().size());
        assertEquals(1003L, result.getList().get(0).getId());
        verify(productListCacheService).getCategoryProducts(1L);
        verify(productMapper, never()).selectPage(any(Page.class), any());
    }

    @Test
    void emptyCategoryCacheShouldReturnEmptyPage() {
        when(productListCacheService.getCategoryProducts(1L)).thenReturn(List.of());
        ProductPageQuery query = query(1L, null, 1, 10);

        PageDTO<ProductVO> result = productService.pageProducts(query, false);

        assertEquals(0L, result.getTotal());
        assertEquals(0L, result.getPages());
        assertEquals(List.of(), result.getList());
    }

    @Test
    void keywordQueryShouldBypassCategoryCache() {
        ProductPageQuery query = query(1L, "跑鞋", 1, 10);

        productService.pageProducts(query, false);

        verify(productListCacheService, never()).getCategoryProducts(any());
        verify(productMapper).selectPage(any(Page.class), any());
    }

    @Test
    void adminQueryShouldBypassCategoryCache() {
        ProductPageQuery query = query(1L, null, 1, 10);

        productService.pageProducts(query, true);

        verify(productListCacheService, never()).getCategoryProducts(any());
        verify(productMapper).selectPage(any(Page.class), any());
    }

    private ProductPageQuery query(Long categoryId, String keyword, int pageNo, int pageSize) {
        ProductPageQuery query = new ProductPageQuery();
        query.setCategoryId(categoryId);
        query.setKeyword(keyword);
        query.setPageNo(pageNo);
        query.setPageSize(pageSize);
        return query;
    }

    private ProductVO product(Long id, String name) {
        ProductVO product = new ProductVO();
        product.setId(id);
        product.setCategoryId(1L);
        product.setCategoryName("跑步装备");
        product.setName(name);
        product.setPrice(100);
        product.setStock(10);
        product.setSold(0);
        product.setStatus(1);
        return product;
    }

    private ProductCategory category(Long id, String name) {
        ProductCategory category = new ProductCategory();
        category.setId(id);
        category.setName(name);
        category.setSort(1);
        category.setStatus(1);
        return category;
    }
}
