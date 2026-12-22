/*
 * 职责：验证商品新增、编辑、上下架在事务提交后失效分类列表、详情与库存缓存。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟 Mapper 与缓存服务，真实 CacheEvictionSupport 验证 afterCommit 行为
 */

package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yuedong.product.domain.dto.ProductFormDTO;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 商品写操作缓存失效测试。
 */
@ExtendWith(MockitoExtension.class)
class ProductServiceCacheInvalidationTest {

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
    private ProductBloomFilterService productBloomFilterService;

    private ProductService productService;

    @BeforeEach
    void setUp() {
        productService = new ProductService(
                categoryMapper, redisTemplate, new ObjectMapper(), productListCacheService,
                productCacheService, productBloomFilterService, new CacheEvictionSupport());
        ReflectionTestUtils.setField(productService, "baseMapper", productMapper);
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new MybatisConfiguration(), ""), Product.class);
        TransactionSynchronizationManager.initSynchronization();
    }

    @AfterEach
    void tearDown() {
        TransactionSynchronizationManager.clearSynchronization();
    }

    @Test
    void saveShouldEvictCategoryOnlyAfterCommit() {
        when(productMapper.insert(any(Product.class))).thenAnswer(inv -> {
            Product entity = inv.getArgument(0);
            entity.setId(1002L);
            return 1;
        });
        ProductFormDTO dto = form(1L, "轻量缓震跑鞋");

        productService.saveProduct(dto);

        verify(productBloomFilterService).add(1002L);
        verify(productListCacheService, never()).evictCategory(any());
        verify(productCacheService, never()).evictDetail(any());
        commit();
        verify(productCacheService).evictDetail(1002L);
        verify(productListCacheService).evictCategory(1L);
    }

    @Test
    void updateShouldEvictOldAndNewCategoryOnlyAfterCommitAndNotOverwriteStock() {
        Product old = product(1001L, 1L);
        when(productMapper.selectById(1001L)).thenReturn(old);
        when(productMapper.updateById(any(Product.class))).thenReturn(1);
        ProductFormDTO dto = form(2L, "骑行头盔");

        productService.updateProduct(1001L, dto);

        org.mockito.ArgumentCaptor<Product> captor = org.mockito.ArgumentCaptor.forClass(Product.class);
        verify(productMapper).updateById(captor.capture());
        org.junit.jupiter.api.Assertions.assertNull(captor.getValue().getStock());
        org.junit.jupiter.api.Assertions.assertNull(captor.getValue().getSold());

        verify(productListCacheService, never()).evictCategory(any());
        verify(productCacheService, never()).evictAll(any());
        commit();
        verify(productCacheService).evictAll(1001L);
        verify(productListCacheService).evictCategory(1L);
        verify(productListCacheService).evictCategory(2L);
    }

    @Test
    void adjustStockShouldUpdateAtomicallyAndEvictAfterCommit() {
        when(productMapper.selectById(1001L)).thenReturn(product(1001L, 1L));
        when(productMapper.adjustStock(1001L, -3)).thenReturn(1);

        productService.adjustStock(1001L, -3);

        verify(productMapper).adjustStock(1001L, -3);
        verify(productCacheService, never()).evictStock(any());
        commit();
        verify(productCacheService).evictStock(1001L);
        verify(productListCacheService).evictCategory(1L);
    }

    @Test
    void changeStatusShouldEvictCategoryOnlyAfterCommit() {
        when(productMapper.selectById(1001L)).thenReturn(product(1001L, 1L));
        when(productMapper.update(isNull(), any())).thenReturn(1);

        productService.changeStatus(1001L, 0);

        verify(productListCacheService, never()).evictCategory(any());
        verify(productCacheService, never()).evictAll(any());
        verify(productBloomFilterService, never()).add(any());
        commit();
        verify(productCacheService).evictAll(1001L);
        verify(productListCacheService).evictCategory(1L);
    }

    @Test
    void relistProductShouldAddBackToBloomFilterAndEvictAfterCommit() {
        when(productMapper.selectById(1001L)).thenReturn(product(1001L, 1L));
        when(productMapper.update(isNull(), any())).thenReturn(1);

        productService.changeStatus(1001L, 1);

        verify(productBloomFilterService).add(1001L);
        verify(productCacheService, never()).evictAll(any());
        commit();
        verify(productCacheService).evictAll(1001L);
        verify(productListCacheService).evictCategory(1L);
    }

    private void commit() {
        for (TransactionSynchronization synchronization : TransactionSynchronizationManager.getSynchronizations()) {
            synchronization.afterCommit();
        }
    }

    private ProductFormDTO form(Long categoryId, String name) {
        ProductFormDTO dto = new ProductFormDTO();
        dto.setCategoryId(categoryId);
        dto.setName(name);
        dto.setPrice(29900);
        dto.setStock(100);
        dto.setStatus(1);
        return dto;
    }

    private Product product(Long id, Long categoryId) {
        Product product = new Product();
        product.setId(id);
        product.setCategoryId(categoryId);
        product.setName("商品");
        product.setPrice(100);
        product.setStock(10);
        product.setSold(0);
        product.setStatus(1);
        return product;
    }
}
