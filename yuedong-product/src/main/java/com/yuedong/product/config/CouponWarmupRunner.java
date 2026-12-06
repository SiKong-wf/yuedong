/*
 * 职责：应用就绪后将数据库中已启用（status=2）且未过期的优惠券自动预热到 Redis。
 * 所属层：config / lifecycle
 * 被谁调用：Spring Boot ApplicationRunner
 * 依赖：CouponService
 */
package com.yuedong.product.config;

import com.yuedong.product.service.CouponService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

/**
 * 优惠券启动预热器。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class CouponWarmupRunner implements ApplicationRunner {

    private final CouponService couponService;

    @Override
    public void run(ApplicationArguments args) {
        try {
            couponService.warmupEnabledCoupons();
        } catch (Exception e) {
            log.warn("启动阶段预热优惠券失败，将在首次访问时按需回源预热", e);
        }
    }
}
