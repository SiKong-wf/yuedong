/*
 * 职责：优惠券创建入参，携带优惠规则、发放配额、时间窗口与初始状态。
 * 所属层：dto（入参对象）
 * 被谁调用：AdminCouponController（POST /admin/coupons）
 * 依赖：jakarta.validation 校验注解；由 CouponService 转为 Coupon 实体
 */

package com.yuedong.product.domain.dto;

import com.fasterxml.jackson.annotation.JsonFormat;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 优惠券表单入参。
 *
 * <p>字段含义：name 券名；discountType 优惠类型（1 无门槛 / 2 折扣）；
 * discountValue 优惠值（无门槛为金额分，折扣为折扣率，如 80 表示 8 折）；
 * totalNum 发放总量；userLimit 每人限领；issueBeginTime/issueEndTime 发放窗口；
 * termDays 领取后有效天数，默认 30；termBeginTime/termEndTime 固定有效期；
 * status 初始状态，默认 2（发放中）。</p>
 *
 * <p>关键约束：name、discountType、discountValue、totalNum、userLimit 必填；
 * 已发放数量与已核销数量不在入参内，创建时由 Service 置 0。</p>
 */
@Data
public class CouponFormDTO {
    @NotBlank(message = "优惠券名称不能为空")
    private String name;
    @NotNull(message = "优惠类型不能为空")
    private Integer discountType;
    @NotNull(message = "优惠值不能为空")
    private Integer discountValue;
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
    private Integer status = 2;
}
