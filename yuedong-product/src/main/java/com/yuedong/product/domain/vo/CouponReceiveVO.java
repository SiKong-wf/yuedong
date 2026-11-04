package com.yuedong.product.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class CouponReceiveVO {
    private Long userCouponId;
    private Long couponId;
}
