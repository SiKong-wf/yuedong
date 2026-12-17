/*
 * 职责：用户优惠券接口，提供领券中心、领取优惠券与我的优惠券分页。
 * 所属层：controller（HTTP 入口）
 * 被谁调用：yuedong-web 前台页面经网关 /api/user-coupons/** 调用
 * 依赖：CouponService；鉴权由网关 JwtAuthFilter 完成，本路径不在公开白名单内，必须携带 Bearer token
 */

package com.yuedong.product.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.UserCouponQuery;
import com.yuedong.product.domain.vo.CouponReceiveVO;
import com.yuedong.product.domain.vo.CouponVO;
import com.yuedong.product.domain.vo.UserCouponVO;
import com.yuedong.product.service.CouponService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 用户优惠券接口。
 *
 * <p>用户身份不通过入参传递，而是由网关写入 X-User-Id 头，再由 yuedong-common 的
 * UserContextFilter 放入 ThreadLocal，Service 层通过 UserContext.getUserId() 读取。</p>
 */
@RestController
@RequestMapping("/user-coupons")
@RequiredArgsConstructor
public class UserCouponController {

    private final CouponService couponService;

    /**
     * 查询领券中心可领取的优惠券。
     *
     * <p>HTTP：GET /user-coupons/available，需登录；只返回发放中（status = 2）
     * 且处于发放时间窗口内的券，并标记当前用户是否已领、是否还有余量。</p>
     */
    @GetMapping("/available")
    public R<List<CouponVO>> available() {
        return R.ok(couponService.available());
    }

    /**
     * 领取优惠券。
     *
     * <p>HTTP：POST /user-coupons/{couponId}/receive，需登录；同一用户短时间内重复点击会被
     * Redis 锁拦截并返回 SERVER_BUSY，超出每人限领或已领完时返回 CONFLICT。</p>
     *
     * @param couponId 券模板 id
     * @return 新生成的用户券 id 与其券模板 id
     */
    @PostMapping("/{couponId}/receive")
    public R<CouponReceiveVO> receive(@PathVariable("couponId") Long couponId,
            @org.springframework.web.bind.annotation.RequestParam(name = "requestId", required = false) String requestId) {
        return R.ok(couponService.receive(couponId, requestId));
    }

    @GetMapping("/receipts/{id}")
    public R<java.util.Map<String, String>> receipt(@PathVariable("id") Long id) {
        return R.ok(java.util.Map.of("status", couponService.receipt(id)));
    }

    /**
     * 分页查询我的优惠券。
     *
     * <p>HTTP：GET /user-coupons/page，需登录；user_id 取自登录态，status 可选。</p>
     */
    @GetMapping("/page")
    public R<PageDTO<UserCouponVO>> page(UserCouponQuery query) {
        return R.ok(couponService.myCoupons(query));
    }
}
