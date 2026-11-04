package com.yuedong.product.domain.dto;

import com.fasterxml.jackson.annotation.JsonFormat;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.time.LocalDateTime;

@Data
public class CouponFormDTO {
    @NotBlank(message = "优惠券名称不能为空")
    private String name;
    @NotNull(message = "优惠类型不能为空")
    private Integer discountType;
    @NotNull(message = "优惠值不能为空")
    private Integer discountValue;
    private Integer thresholdAmount = 0;
    private Integer maxDiscountAmount = 0;
    @NotNull(message = "发放总量不能为空")
    private Integer totalNum;
    @NotNull(message = "每人限领不能为空")
    private Integer userLimit;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime issueBeginTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime issueEndTime;
    private Integer termDays = 30;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime termBeginTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime termEndTime;
    private Integer status = 3;
}
