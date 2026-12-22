/*
 * 职责：sport_order_item 表实体，保存订单中每个商品的名称、封面、单价等下单快照。
 * 所属层：entity（数据实体）
 * 被谁调用：SportOrderItemMapper、OrderService、SeckillService、SeckillOrderConsumer
 * 依赖：sport_order_item 表、sport_order / product 表（逻辑外键）
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * price、discountAmount、realAmount 单位均为分；名称、封面与单价为下单快照，后续不随商品变更；
 * 取消订单时按 quantity 原样回补库存。
 */
@Data
@TableName("sport_order_item")
public class SportOrderItem {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long orderId;
    private Long productId;
    private String productName;
    private String productCover;
    private Integer price;
    private Integer quantity;
    private Integer discountAmount;
    private Integer realAmount;
    private LocalDateTime createTime;
}
