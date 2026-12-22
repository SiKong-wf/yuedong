/*
 * 职责：管理端优惠券接口，提供券列表、创建、预热、启用发放、校准预热与暂停发放。
 * 所属层：controller（HTTP 入口）
 * 被谁调用：yuedong-web 管理后台经网关 /api/admin/coupons/** 调用
 * 依赖：CouponService；鉴权由网关 JwtAuthFilter 完成，/api/admin/** 要求 Bearer token 且 role = ADMIN
 */

package com.yuedong.product.controller;

import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.CouponFormDTO;
import com.yuedong.product.domain.vo.CouponVO;
import com.yuedong.product.service.CouponService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 管理端权限完全依赖网关对 /api/admin/** 的角色拦截，本类内不做额外角色判断；
 * 券状态由 issue（置为 2 已启用）、pause（置为 3 暂停）及定时任务（到期置为 4 已结束）流转。
 */
@RestController
@RequestMapping("/admin/coupons")
@RequiredArgsConstructor
public class AdminCouponController {

    private final CouponService couponService;

    /** 查询全部优惠券（含已暂停、已结束），按创建时间倒序。 */
    @GetMapping("/list")
    public R<List<CouponVO>> list() {
        return R.ok(couponService.listAll());
    }

    /** 创建优惠券（已发放数与已核销数由服务端置 0）。 */
    @PostMapping
    public R<Void> create(@Valid @RequestBody CouponFormDTO dto) {
        couponService.createCoupon(dto);
        return R.ok();
    }

    /** 独立预热：把券模板元信息、剩余名额与用户已领计数加载进 Redis，不改变数据库 status。 */
    @PutMapping("/{id}/preheat")
    public R<Void> preheat(@PathVariable("id") Long id) {
        couponService.preheat(id);
        return R.ok();
    }

    /** 启用发放：状态置为 2，发放开始时间为空时补为当前时间，未预热时自动预热。 */
    @PutMapping("/{id}/issue")
    public R<Void> issue(@PathVariable("id") Long id) {
        couponService.issue(id);
        return R.ok();
    }

    /** 校准预热：以数据库真实余量与用户已领计数覆盖重建 Redis 缓存。 */
    @PutMapping("/{id}/reheat")
    public R<Void> reheat(@PathVariable("id") Long id) {
        couponService.reheat(id);
        return R.ok();
    }

    /** 暂停发放（状态置为 3）；已领取的券仍可正常使用。 */
    @PutMapping("/{id}/pause")
    public R<Void> pause(@PathVariable("id") Long id) {
        couponService.pause(id);
        return R.ok();
    }
}
