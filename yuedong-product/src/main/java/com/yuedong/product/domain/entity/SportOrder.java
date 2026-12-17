/*
 * 职责：sport_order 表实体，记录运动商品订单的金额、状态与关键时间点。
 * 所属层：entity（数据实体）
 * 被谁调用：SportOrderMapper、OrderService（下单、支付、取消、超时关单、分页查询）
 * 依赖：sport_order 表；金额单位为分
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动商品订单实体。
 *
 * <p>字段含义：orderNo 对外订单号（YD + 毫秒时间戳 + 4 位随机数）；
 * requestId 下单请求号，配合唯一索引 uk_request_id 实现接口幂等；
 * totalAmount 商品总额；discountAmount 优惠金额；payAmount 实付金额；
 * couponIds 使用的用户券 id，字符串存储，当前一次下单最多使用一张；
 * status 状态（0 待支付 / 1 已支付 / 2 已取消 / 3 已完成 / 4 已退款）；
 * payTime 支付时间；closeTime 关闭时间。</p>
 *
 * <p>关键约束：本服务只实现 0 → 1（模拟支付）与 0 → 2（用户取消或超时关单）两条流转，
 * 状态更新必须带原状态条件，避免并发重复取消导致重复回补库存。</p>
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
