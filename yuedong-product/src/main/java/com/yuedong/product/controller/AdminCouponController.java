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

@RestController
@RequestMapping("/admin/coupons")
@RequiredArgsConstructor
public class AdminCouponController {

    private final CouponService couponService;

    @GetMapping("/list")
    public R<List<CouponVO>> list() {
        return R.ok(couponService.listAll());
    }

    @PostMapping
    public R<Void> create(@Valid @RequestBody CouponFormDTO dto) {
        couponService.createCoupon(dto);
        return R.ok();
    }

    @PutMapping("/{id}/issue")
    public R<Void> issue(@PathVariable("id") Long id) {
        couponService.issue(id);
        return R.ok();
    }

    @PutMapping("/{id}/pause")
    public R<Void> pause(@PathVariable("id") Long id) {
        couponService.pause(id);
        return R.ok();
    }
}
