package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDateTime;

@Data
public class CouponVO {
    private Long id;
    private String name;
    private Integer discountType;
    private Integer discountValue;
    private Integer thresholdAmount;
    private Integer maxDiscountAmount;
    private Integer termDays;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime issueBeginTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime issueEndTime;
    private Integer totalNum;
    private Integer issueNum;
    private Integer userLimit;
    private Integer status;
    private Boolean received;
    private Boolean available;
}
