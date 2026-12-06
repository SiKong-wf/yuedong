/*
 * 职责：coupon 表实体，映射优惠券模板，包括优惠规则、发放配额、领取与使用时间窗口、状态。
 * 所属层：entity（数据实体）
 * 被谁调用：CouponMapper、CouponService（发放/暂停/领券/试算优惠）、OrderService（下单算折扣）
 * 依赖：coupon 表；金额单位均为分
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 优惠券模板实体。
 *
 * <p>字段含义：name 券名；discountType 优惠类型（1 无门槛 / 2 折扣）；
 * discountValue 优惠值（无门槛为减免金额分，折扣为折扣率，如 80 表示 8 折）；
 * totalNum 发放总量；issueNum 已发放数量；usedNum 已核销数量；userLimit 每人限领数量；
 * issueBeginTime/issueEndTime 发放时间窗口；termDays 领取后有效天数；
 * termBeginTime/termEndTime 固定有效期；status 状态（1 待发放 / 2 发放中 / 3 暂停 / 4 已结束）。</p>
 *
 * <p>关键约束：本服务只使用 status = 2（发放中）与 status = 3（暂停）两个状态；
 * issueNum、usedNum 只能通过 CouponMapper 的原子 SQL 增减，保证不超发、计数不为负。</p>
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
    private LocalDateTime termBeginTime;
    private LocalDateTime termEndTime;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
