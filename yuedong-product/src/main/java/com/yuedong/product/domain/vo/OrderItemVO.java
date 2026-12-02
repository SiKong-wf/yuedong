/*
 * 职责：订单明细返回体，展示下单时的商品快照与金额分摊。
 * 所属层：vo（出参对象）
 * 被谁调用：OrderVO 内嵌使用，随 OrderController 各接口返回
 * 依赖：由 OrderService#toItemVO 从 SportOrderItem 转换
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/**
 * 订单商品明细。
 *
 * <p>字段含义：productId 商品 id；productName/productCover 下单时快照；price 单价（分）；
 * quantity 数量；discountAmount 分摊优惠；realAmount 本行实付金额。</p>
 */
@Data
public class OrderItemVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long productId;
    private String productName;
    private String productCover;
    private Integer price;
    private Integer quantity;
    private Integer discountAmount;
    private Integer realAmount;
}
