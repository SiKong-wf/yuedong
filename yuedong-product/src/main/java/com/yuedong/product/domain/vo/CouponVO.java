/*
 * 职责：优惠券返回体，用于领券中心列表与后台券列表。
 * 所属层：vo（出参对象）
 * 被谁调用：UserCouponController（/user-coupons/available）、AdminCouponController（/admin/coupons/list）
 * 依赖：由 CouponService#toVO 从 Coupon 实体复制，领券中心额外填充 received 与 available
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 优惠券展示对象。
 *
 * <p>字段含义：name 券名；discountType 优惠类型（1 每满减 / 2 折扣 / 3 无门槛 / 4 满减）；
 * discountValue 优惠值；thresholdAmount 使用门槛；maxDiscountAmount 最高优惠；termDays 有效天数；
 * issueBeginTime/issueEndTime 发放窗口；totalNum 总量；issueNum 已发放；userLimit 每人限领；
 * status 券状态；received 当前用户是否已领过（后台列表中为空）；available 是否还有余量可领。</p>
 */
@Data
public class CouponVO {
    @JsonSerialize(using = ToStringSerializer.class)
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
