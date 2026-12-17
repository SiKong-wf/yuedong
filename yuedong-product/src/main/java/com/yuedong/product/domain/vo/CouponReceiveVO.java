/*
 * 职责：领券成功返回体，回传新生成的用户券 id 与其来源券模板 id。
 * 所属层：vo（出参对象）
 * 被谁调用：UserCouponController（POST /user-coupons/{couponId}/receive）
 * 依赖：由 CouponService#receive 直接构造
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 领券结果。
 *
 * <p>字段含义：userCouponId 新生成的用户券 id，后续下单使用；couponId 对应的券模板 id。
 * 前端可据此立即跳转到“我的优惠券”。</p>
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
