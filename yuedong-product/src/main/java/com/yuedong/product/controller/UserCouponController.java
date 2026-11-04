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

@RestController
@RequestMapping("/user-coupons")
@RequiredArgsConstructor
public class UserCouponController {

    private final CouponService couponService;

    @GetMapping("/available")
    public R<List<CouponVO>> available() {
        return R.ok(couponService.available());
    }

    @PostMapping("/{couponId}/receive")
    public R<CouponReceiveVO> receive(@PathVariable("couponId") Long couponId) {
        return R.ok(couponService.receive(couponId));
    }

    @GetMapping("/page")
    public R<PageDTO<UserCouponVO>> page(UserCouponQuery query) {
        return R.ok(couponService.myCoupons(query));
    }
}
