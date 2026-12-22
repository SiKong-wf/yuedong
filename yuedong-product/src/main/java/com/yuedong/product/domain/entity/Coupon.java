/*
 * 职责：coupon 表实体，映射优惠券模板，包括优惠规则、发放配额、领取与使用时间窗口、状态。
 * 所属层：entity（数据实体）
 * 被谁调用：CouponMapper、CouponService、CouponReceiveConsumer、OrderService
 * 依赖：coupon 表；金额单位均为分
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * discountType：1 无门槛 / 2 折扣；discountValue：无门槛为减免金额（分），折扣为折扣率（如 80 表示 8 折）；
 * status：1 待发放 / 2 已启用（是否可领由发放时间窗口决定） / 3 暂停 / 4 已结束（到期由定时任务自动结束）。
 *
 * <p>关键约束：issueNum、usedNum 只能通过 CouponMapper 的原子 SQL 增减，保证不超发、计数不为负。</p>
 */
@Data
@TableName("coupon")
public class Coupon {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private String name;
    private Integer discountType;
    private Integer discountValue;
    private Integer totalNum;
    private Integer issueNum;
    private Integer usedNum;
    private Integer userLimit;
    private LocalDateTime issueBeginTime;
    private LocalDateTime issueEndTime;
    private Integer termDays;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
