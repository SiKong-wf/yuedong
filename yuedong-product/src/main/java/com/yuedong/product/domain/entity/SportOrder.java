/*
 * 职责：sport_order 表实体，记录运动商品订单的金额、状态与关键时间点。
 * 所属层：entity（数据实体）
 * 被谁调用：SportOrderMapper、OrderService、SeckillService、SeckillOrderConsumer
 * 依赖：sport_order 表；金额单位为分
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * orderNo 格式为 YD + 毫秒时间戳 + 4 位随机数；requestId 配合 uk_request_id 实现下单幂等；
 * couponIds 字符串存储（当前单次下单最多一张）；seckillId 非空表示秒杀订单；
 * status：0 待支付 / 1 已支付 / 2 已取消 / 3 已完成 / 4 已退款。
 *
 * <p>关键约束：当前仅支持 0 → 1（模拟支付）与 0 → 2（用户取消或超时关单）流转，
 * 状态更新必须带原状态条件，防止并发重复取消导致重复回补库存。</p>
 */
@Data
@TableName("sport_order")
public class SportOrder {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private String orderNo;
    private String requestId;
    private Long userId;
    private Integer totalAmount;
    private Integer discountAmount;
    private Integer payAmount;
    private String couponIds;
    private Long seckillId;
    private Integer status;
    private LocalDateTime payTime;
    private LocalDateTime expireAt;
    private LocalDateTime closeTime;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
