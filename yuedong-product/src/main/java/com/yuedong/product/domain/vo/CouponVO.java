/*
 * 职责：优惠券返回体，用于领券中心列表与后台券列表。
 * 所属层：vo（出参对象）
 * 被谁调用：UserCouponController（/user-coupons/available）、AdminCouponController（/admin/coupons/list）
 * 依赖：由 CouponService 组装，领券中心额外填充余量与当前用户领取资格字段
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * discountType：1 无门槛 / 2 折扣；discountValue：无门槛为减免金额（分），折扣为折扣率；
 * status：1 待发放 / 2 已启用 / 3 暂停 / 4 已结束；
 * received、available、receivedCount、remainingLimit、canReceive、canUseNow 仅领券中心填充，后台列表中为空。
 */
@Data
public class CouponVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    private String name;
    private Integer discountType;
    private Integer discountValue;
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
    private Integer receivedCount;
    private Integer remainingLimit;
    private Boolean canReceive;
    private Boolean canUseNow;
}
