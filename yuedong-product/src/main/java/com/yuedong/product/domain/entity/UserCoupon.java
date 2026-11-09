/*
 * 职责：user_coupon 表实体，记录用户已领取的每一张券及其有效期与使用状态。
 * 所属层：entity（数据实体）
 * 被谁调用：UserCouponMapper、CouponService（领券落库、我的券分页）、OrderService（核销与退还）
 * 依赖：user_coupon 表、coupon 表（逻辑外键 coupon_id）
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 用户优惠券实体（券实例）。
 *
 * <p>字段含义：userId 持有人；couponId 关联的券模板；requestId 领券请求号，用于消费幂等；
 * termBeginTime/termEndTime 本张券的实际生效与失效时间；usedTime 使用时间；
 * status 状态（1 未使用 / 2 已使用 / 3 已过期）。</p>
 *
 * <p>关键约束：requestId 上有唯一索引 uk_request_id，重复插入会被数据库拒绝，是领券幂等的兜底；
 * 状态流转只允许 1 → 2（下单核销）与 2 → 1（取消订单退还）。</p>
 */
@Data
@TableName("user_coupon")
public class UserCoupon {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long userId;
    private Long couponId;
    private String requestId;
    private LocalDateTime termBeginTime;
    private LocalDateTime termEndTime;
    private LocalDateTime usedTime;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
