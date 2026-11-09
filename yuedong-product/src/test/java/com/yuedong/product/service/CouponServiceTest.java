/*
 * 职责：CouponService#calculateDiscount 的单元测试，覆盖满减、无门槛、折扣、每满减四类规则与门槛校验。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：无 Spring 上下文，直接 new CouponService(null, null) 只测纯计算逻辑
 */

package com.yuedong.product.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.product.domain.entity.Coupon;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

/**
 * 优惠试算单元测试。
 *
 * <p>只依赖纯函数 calculateDiscount，因此构造 CouponService 时传入 null 的 Mapper 与 Redis 模板；
 * 金额单位均为分，断言用的是分。</p>
 */
class CouponServiceTest {

    private final CouponService couponService = new CouponService(null, null);

    /**
     * 类型 4 满减：达到门槛时按 discountValue 直减。
     */
    @Test
    void fullReductionShouldApplyWhenThresholdReached() {
        Coupon coupon = coupon(4, 3000, 20000, 0);
        assertEquals(3000, couponService.calculateDiscount(coupon, 29900));
    }

    /**
     * 类型 4 满减：订单金额低于门槛时应抛 BizException。
     */
    @Test
    void fullReductionShouldRejectBelowThreshold() {
        Coupon coupon = coupon(4, 3000, 20000, 0);
        assertThrows(BizException.class, () -> couponService.calculateDiscount(coupon, 19900));
    }

    /**
     * 类型 3 无门槛立减：优惠金额不超过订单总额。
     */
    @Test
    void noThresholdShouldCapAtOrderAmount() {
        Coupon coupon = coupon(3, 1000, 0, 0);
        assertEquals(1000, couponService.calculateDiscount(coupon, 5000));
        assertEquals(500, couponService.calculateDiscount(coupon, 500));
    }

    /**
     * 类型 2 折扣：8 折且优惠金额受 maxDiscountAmount 上限约束。
     */
    @Test
    void rateDiscountShouldRespectMaxAmount() {
        Coupon coupon = coupon(2, 80, 10000, 2500);
        assertEquals(2000, couponService.calculateDiscount(coupon, 10000));
    }

    /**
     * 类型 1 每满减：按门槛的整数倍累加优惠。
     */
    @Test
    void perPriceDiscountShouldMultiplyTimes() {
        Coupon coupon = coupon(1, 500, 10000, 0);
        assertEquals(1000, couponService.calculateDiscount(coupon, 25000));
    }

    /**
     * 构造测试用券模板，只设置优惠试算需要的四个字段。
     */
    private Coupon coupon(int type, int value, int threshold, int max) {
        Coupon coupon = new Coupon();
        coupon.setDiscountType(type);
        coupon.setDiscountValue(value);
        coupon.setThresholdAmount(threshold);
        coupon.setMaxDiscountAmount(max);
        return coupon;
    }
}
