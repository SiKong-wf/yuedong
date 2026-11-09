/*
 * 职责：sport_order_item 表实体，保存订单中每个商品的名称、封面、单价等下单快照。
 * 所属层：entity（数据实体）
 * 被谁调用：SportOrderItemMapper、OrderService（写明细、按订单查明细、取消时按明细回补库存）
 * 依赖：sport_order_item 表、sport_order / product 表（逻辑外键）
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 订单明细实体。
 *
 * <p>字段含义：orderId 所属订单；productId 商品 id；productName/productCover 下单时的名称与封面快照；
 * price 下单时单价（分）；quantity 数量；discountAmount 分摊优惠金额；
 * realAmount 本行实付金额。</p>
 *
 * <p>关键约束：快照字段只在下单时写入，之后不随商品变更；取消订单时按 quantity 原样回补库存。</p>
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
