/*
 * 职责：验证下单扣库存和取消回补库存在事务提交后失效分类列表与库存缓存。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Mockito 模拟订单 Mapper，真实 CacheEvictionSupport 验证 afterCommit
 */

package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.yuedong.common.context.UserContext;
import com.yuedong.product.domain.dto.OrderCreateDTO;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.SportOrder;
import com.yuedong.product.domain.entity.SportOrderItem;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.ProductMapper;
import com.yuedong.product.mapper.SeckillProductMapper;
import com.yuedong.product.mapper.SportOrderItemMapper;
import com.yuedong.product.mapper.SportOrderMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 订单库存变更后的分类缓存失效测试。
 */
@ExtendWith(MockitoExtension.class)
class OrderServiceCacheInvalidationTest {

    @Mock
    private ProductMapper productMapper;

    @Mock
    private SeckillProductMapper seckillProductMapper;

    @Mock
    private CouponMapper couponMapper;

    @Mock
    private UserCouponMapper userCouponMapper;

    @Mock
    private SportOrderMapper orderMapper;

    @Mock
    private SportOrderItemMapper orderItemMapper;

    @Mock
    private CouponService couponService;

    @Mock
    private ProductListCacheService productListCacheService;

    @Mock
    private ProductCacheService productCacheService;

    @Mock
    private SeckillCacheService seckillCacheService;

    private OrderService orderService;

    @BeforeEach
    void setUp() {
        orderService = new OrderService(
                productMapper, seckillProductMapper, couponMapper, userCouponMapper, orderMapper,
                orderItemMapper, couponService, productListCacheService, productCacheService,
                seckillCacheService, new CacheEvictionSupport());
        UserContext.set(1L, "tester", "USER");
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, SportOrder.class);
        TableInfoHelper.initTableInfo(assistant, SportOrderItem.class);
        TransactionSynchronizationManager.initSynchronization();
    }

    @AfterEach
    void tearDown() {
        TransactionSynchronizationManager.clearSynchronization();
        UserContext.clear();
    }

    @Test
    void rejectingOverflowPreventsNegativeOrderTotals() {
        org.junit.jupiter.api.Assertions.assertThrows(com.yuedong.common.exception.BizException.class,
                () -> OrderService.checkedTotal(1_200_000_000, 2));
    }

    @Test
    void cancellationMustReportConcurrentPayment() {
        SportOrder order = new SportOrder();
        order.setId(3006L);
        order.setUserId(1L);
        order.setStatus(0);
        when(orderMapper.selectById(3006L)).thenReturn(order);
        SportOrder paid = new SportOrder();
        paid.setStatus(1);
        when(orderMapper.lockById(3006L)).thenReturn(paid);
        org.junit.jupiter.api.Assertions.assertThrows(com.yuedong.common.exception.BizException.class,
                () -> orderService.cancel(3006L));
        verify(productMapper, never()).incrStock(any(), org.mockito.ArgumentMatchers.anyInt());
    }

    @Test
    void cancelledOrderCannotLoseItsCoupon() {
        SportOrder order = new SportOrder();
        order.setId(3007L);
        order.setUserId(1L);
        order.setStatus(0);
        order.setCouponIds("42");
        when(orderMapper.selectById(3007L)).thenReturn(order);
        when(orderMapper.update(isNull(), any())).thenReturn(1);
        SportOrderItem item = new SportOrderItem();
        item.setProductId(1001L);
        item.setQuantity(1);
        when(orderItemMapper.selectList(any())).thenReturn(List.of(item));
        when(productMapper.incrStock(1001L, 1)).thenReturn(1);
        var coupon = new com.yuedong.product.domain.entity.UserCoupon();
        coupon.setId(42L);
        coupon.setUserId(1L);
        when(userCouponMapper.selectById(42L)).thenReturn(coupon);
        org.junit.jupiter.api.Assertions.assertThrows(com.yuedong.common.exception.BizException.class,
                () -> orderService.cancel(3007L));
        verify(userCouponMapper).update(isNull(), any());
    }

    @Test
    void createShouldEvictCategoryOnlyAfterCommit() {
        when(orderMapper.selectOne(any())).thenReturn(null);
        when(productMapper.selectById(1001L)).thenReturn(product(1001L, 1L));
        when(productMapper.decrStock(1001L, 1)).thenReturn(1);
        OrderCreateDTO dto = new OrderCreateDTO();
        dto.setProductId(1001L);
        dto.setQuantity(1);
        dto.setRequestId("request-1");

        orderService.create(dto);

        verify(productListCacheService, never()).evictCategory(any());
        verify(productCacheService, never()).evictStock(any());
        commit();
        verify(productCacheService).evictStock(1001L);
        verify(productListCacheService).evictCategory(1L);
    }

    @Test
    void cancelShouldEvictCategoryOnlyAfterCommit() {
        SportOrder order = new SportOrder();
        order.setId(3001L);
        order.setUserId(1L);
        order.setStatus(0);
        when(orderMapper.selectById(3001L)).thenReturn(order);
        when(orderMapper.update(isNull(), any())).thenReturn(1);

        SportOrderItem item = new SportOrderItem();
        item.setOrderId(3001L);
        item.setProductId(1001L);
        item.setQuantity(1);
        when(orderItemMapper.selectList(any())).thenReturn(List.of(item));
        when(productMapper.incrStock(1001L, 1)).thenReturn(1);
        when(productMapper.selectById(1001L)).thenReturn(product(1001L, 1L));

        orderService.cancel(3001L);

        verify(productListCacheService, never()).evictCategory(any());
        verify(productCacheService, never()).evictStock(any());
        commit();
        verify(productCacheService).evictStock(1001L);
        verify(productListCacheService).evictCategory(1L);
    }

    @Test
    void cancelSeckillOrderShouldRestoreSeckillStockAfterCommit() {
        SportOrder order = new SportOrder();
        order.setId(3002L);
        order.setUserId(1L);
        order.setSeckillId(88L);
        order.setStatus(0);
        when(orderMapper.selectById(3002L)).thenReturn(order);
        when(orderMapper.update(isNull(), any())).thenReturn(1);

        SportOrderItem item = new SportOrderItem();
        item.setOrderId(3002L);
        item.setProductId(1001L);
        item.setQuantity(2);
        when(orderItemMapper.selectList(any())).thenReturn(List.of(item));
        when(seckillProductMapper.incrStock(88L, 2)).thenReturn(1);
        orderService.cancel(3002L);

        verify(seckillProductMapper).incrStock(88L, 2);
        verify(productMapper, never()).incrStock(any(), org.mockito.ArgumentMatchers.anyInt());
        verify(orderMapper).markCancelled(order);
        verify(seckillCacheService, never()).clearLocalSoldOut(any());
        commit();
        verify(seckillCacheService).clearLocalSoldOut(88L);
    }

    @Test
    void cancelWhenConcurrentUpdateReturnsZeroShouldNotRestoreStock() {
        SportOrder order = new SportOrder();
        order.setId(3003L);
        order.setUserId(1L);
        order.setSeckillId(88L);
        order.setStatus(0);
        when(orderMapper.selectById(3003L)).thenReturn(order);
        when(orderMapper.update(isNull(), any())).thenReturn(0);
        SportOrder cancelled = new SportOrder();
        cancelled.setStatus(2);
        when(orderMapper.lockById(3003L)).thenReturn(cancelled);
        orderService.cancel(3003L);

        verify(seckillProductMapper, never()).incrStock(any(), org.mockito.ArgumentMatchers.anyInt());
        verify(orderMapper, never()).markCancelled(any());
        verify(seckillCacheService, never()).clearLocalSoldOut(any());
    }

    @Test
    void payWhenOrderAlreadyClosedShouldThrowConflict() {
        SportOrder pending = new SportOrder();
        pending.setId(3004L);
        pending.setUserId(1L);
        pending.setStatus(0);

        SportOrder closed = new SportOrder();
        closed.setId(3004L);
        closed.setUserId(1L);
        closed.setStatus(2);

        when(orderMapper.selectById(3004L)).thenReturn(pending);
        when(orderMapper.lockById(3004L)).thenReturn(closed);
        when(orderMapper.update(isNull(), any())).thenReturn(0);

        org.junit.jupiter.api.Assertions.assertThrows(
                com.yuedong.common.exception.BizException.class, () -> orderService.pay(3004L));
    }

    @Test
    void closeTimeoutSeckillOrderShouldCancelAndRollbackRedisAfterCommit() {
        SportOrder pending = new SportOrder();
        pending.setId(3005L);
        pending.setUserId(1L);
        pending.setSeckillId(88L);
        pending.setStatus(0);
        when(orderMapper.selectById(3005L)).thenReturn(pending);
        when(orderMapper.update(isNull(), any())).thenReturn(1);

        SportOrderItem item = new SportOrderItem();
        item.setOrderId(3005L);
        item.setProductId(1001L);
        item.setQuantity(1);
        when(orderItemMapper.selectList(any())).thenReturn(List.of(item));
        pending.setExpireAt(java.time.LocalDateTime.now().minusMinutes(1));
        when(seckillProductMapper.incrStock(88L, 1)).thenReturn(1);
        orderService.closeTimeoutSeckillOrder(3005L);

        verify(seckillProductMapper).incrStock(88L, 1);
        commit();
        verify(orderMapper).markCancelled(pending);
        verify(seckillCacheService).clearLocalSoldOut(88L);
    }

    @Test
    void createWithAlreadyUsedCouponShouldRejectAndRollback() {
        when(orderMapper.selectOne(any())).thenReturn(null);
        when(productMapper.selectById(1001L)).thenReturn(product(1001L, 1L));
        com.yuedong.product.domain.entity.UserCoupon uc = new com.yuedong.product.domain.entity.UserCoupon();
        uc.setId(8001L);
        uc.setUserId(1L);
        uc.setCouponId(2001L);
        uc.setStatus(1);
        when(userCouponMapper.selectById(8001L)).thenReturn(uc);
        com.yuedong.product.domain.entity.Coupon coupon = new com.yuedong.product.domain.entity.Coupon();
        coupon.setId(2001L);
        coupon.setDiscountType(1);
        coupon.setDiscountValue(20);
        when(couponMapper.selectById(2001L)).thenReturn(coupon);
        when(couponService.calculateDiscount(coupon, 100)).thenReturn(20);
        when(productMapper.decrStock(1001L, 1)).thenReturn(1);
        when(userCouponMapper.update(isNull(), any())).thenReturn(0);

        OrderCreateDTO dto = new OrderCreateDTO();
        dto.setProductId(1001L);
        dto.setQuantity(1);
        dto.setUserCouponId(8001L);
        dto.setRequestId("req-concurrent-coupon");

        org.junit.jupiter.api.Assertions.assertThrows(
                com.yuedong.common.exception.BizException.class, () -> orderService.create(dto));
    }

    private void commit() {
        for (TransactionSynchronization synchronization : TransactionSynchronizationManager.getSynchronizations()) {
            synchronization.afterCommit();
        }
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
