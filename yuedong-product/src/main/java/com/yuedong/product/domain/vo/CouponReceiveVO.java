/*
 * 职责：异步领券受理返回体，回传预生成的用户券 id、来源券模板 id 与排队状态。
 * 所属层：vo（出参对象）
 * 被谁调用：UserCouponController（POST /user-coupons/{couponId}/receive）
 * 依赖：由 CouponService#receive 构造
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 固定返回 status = "QUEUING"；前端可凭 userCouponId 轮询 /user-coupons/receipts/{id} 获取最终发券状态。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class CouponReceiveVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long userCouponId;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long couponId;

    public String getStatus() {
        return "QUEUING";
    }
}
