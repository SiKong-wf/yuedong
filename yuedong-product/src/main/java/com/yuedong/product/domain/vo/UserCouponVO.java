/*
 * 职责：我的优惠券列表项返回体，合并用户券实例与券模板的展示字段。
 * 所属层：vo（出参对象）
 * 被谁调用：UserCouponController（GET /user-coupons/page）
 * 依赖：由 CouponService#myCoupons 组装 user_coupon 与 coupon 两张表的数据
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 我的优惠券展示对象。
 *
 * <p>字段含义：id 用户券 id（下单时传 userCouponId 就用这个值）；couponId 券模板 id；
 * name/discountType/discountValue/thresholdAmount/maxDiscountAmount 来自券模板；
 * termBeginTime/termEndTime 本张券的有效期；status 券状态（1 未使用 / 2 已使用 / 3 已过期）。</p>
 */
@Data
public class UserCouponVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    @JsonSerialize(using = ToStringSerializer.class)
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
