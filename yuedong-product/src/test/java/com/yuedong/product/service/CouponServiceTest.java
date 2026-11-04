package com.yuedong.product.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.product.domain.entity.Coupon;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class CouponServiceTest {

    private final CouponService couponService = new CouponService(null, null);

    @Test
    void fullReductionShouldApplyWhenThresholdReached() {
        Coupon coupon = coupon(4, 3000, 20000, 0);
        assertEquals(3000, couponService.calculateDiscount(coupon, 29900));
    }

    @Test
    void fullReductionShouldRejectBelowThreshold() {
        Coupon coupon = coupon(4, 3000, 20000, 0);
        assertThrows(BizException.class, () -> couponService.calculateDiscount(coupon, 19900));
    }

    @Test
    void noThresholdShouldCapAtOrderAmount() {
        Coupon coupon = coupon(3, 1000, 0, 0);
        assertEquals(1000, couponService.calculateDiscount(coupon, 5000));
        assertEquals(500, couponService.calculateDiscount(coupon, 500));
    }

    @Test
    void rateDiscountShouldRespectMaxAmount() {
        Coupon coupon = coupon(2, 80, 10000, 2500);
        assertEquals(2000, couponService.calculateDiscount(coupon, 10000));
    }

    @Test
    void perPriceDiscountShouldMultiplyTimes() {
        Coupon coupon = coupon(1, 500, 10000, 0);
        assertEquals(1000, couponService.calculateDiscount(coupon, 25000));
    }

    private Coupon coupon(int type, int value, int threshold, int max) {
        Coupon coupon = new Coupon();
        coupon.setDiscountType(type);
        coupon.setDiscountValue(value);
        coupon.setThresholdAmount(threshold);
        coupon.setMaxDiscountAmount(max);
        return coupon;
    }
}
