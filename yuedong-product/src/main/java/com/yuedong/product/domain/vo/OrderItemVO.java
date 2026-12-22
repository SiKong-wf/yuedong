/*
 * 职责：订单明细返回体，展示下单时的商品快照与金额分摊。
 * 所属层：vo（出参对象）
 * 被谁调用：OrderVO 内嵌使用，随 OrderController / SeckillController 返回
 * 依赖：由 OrderService / SeckillService 从 SportOrderItem 转换
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/** price、discountAmount、realAmount 单位均为分；productName、productCover 为下单时快照。 */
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
