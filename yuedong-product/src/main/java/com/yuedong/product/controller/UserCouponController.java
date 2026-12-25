/*
 * 职责：用户优惠券接口，提供领券中心、异步领券、领券回执查询与我的优惠券分页。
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
 * 用户身份由网关写入 X-User-Id 请求头并经 UserContextFilter 注入 ThreadLocal，Service 通过 UserContext 读取。
 */
@RestController
@RequestMapping("/user-coupons")
@RequiredArgsConstructor
public class UserCouponController {

    private final CouponService couponService;

    /** 查询领券中心已启用（status = 2）且未结束的优惠券，附带余量与当前用户领取资格。 */
    @GetMapping("/available")
    public R<List<CouponVO>> available() {
        return R.ok(couponService.available());
    }

    /** 签发带服务端时间戳与签名的领券请求令牌（用于售罄挡板时间窗防穿透与幂等重试）。 */
    @PostMapping("/{couponId}/token")
    public R<java.util.Map<String, String>> issueToken(@PathVariable("couponId") Long couponId) {
        return R.ok(java.util.Map.of("requestId", couponService.issueReceiveToken(couponId)));
    }

    /** 异步领取优惠券（Redis Lua 原子预扣 + MQ 异步落库）；可选 requestId 保证重试幂等，返回 QUEUING 与预生成 userCouponId。 */
    @PostMapping("/{couponId}/receive")
    public R<CouponReceiveVO> receive(@PathVariable("couponId") Long couponId,
            @org.springframework.web.bind.annotation.RequestParam(name = "requestId", required = false) String requestId) {
        return R.ok(couponService.receive(couponId, requestId));
    }

    /** 轮询异步领券回执状态（QUEUING / ISSUED / FAILED）。 */
    @GetMapping("/receipts/{id}")
    public R<java.util.Map<String, String>> receipt(@PathVariable("id") Long id) {
        return R.ok(java.util.Map.of("status", couponService.receipt(id)));
    }

    @GetMapping("/page")
    public R<PageDTO<UserCouponVO>> page(UserCouponQuery query) {
        return R.ok(couponService.myCoupons(query));
    }
}
