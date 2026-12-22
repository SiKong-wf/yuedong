/*
 * 职责：user_coupon 表实体，记录用户已领取的每一张券及其有效期与使用状态。
 * 所属层：entity（数据实体）
 * 被谁调用：UserCouponMapper、CouponService、CouponReceiveConsumer、OrderService
 * 依赖：user_coupon 表、coupon 表（逻辑外键 coupon_id）
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * status：1 未使用 / 2 已使用 / 3 已过期；状态流转为 1 → 2（下单核销）、2 → 1（取消订单退还）、1 → 3（到期自动过期）。
 *
 * <p>关键约束：异步领券在发送 MQ 前预生成雪花 id，消费者指定该 id 插入，借主键唯一约束天然幂等。</p>
 */
@Data
@TableName("user_coupon")
public class UserCoupon {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long userId;
    private Long couponId;
    private LocalDateTime termBeginTime;
    private LocalDateTime termEndTime;
    private LocalDateTime usedTime;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
