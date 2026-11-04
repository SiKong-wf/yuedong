package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDateTime;

@Data
public class UserCouponVO {
    private Long id;
    private Long couponId;
    private String name;
    private Integer discountType;
    private Integer discountValue;
    private Integer thresholdAmount;
    private Integer maxDiscountAmount;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime termBeginTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime termEndTime;
    private Integer status;
}
