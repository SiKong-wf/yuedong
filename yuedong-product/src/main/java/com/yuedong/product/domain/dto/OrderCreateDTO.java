/*
 * 职责：下单入参，包含商品、数量、可选优惠券与幂等请求号。
 * 所属层：dto（入参对象）
 * 被谁调用：OrderController（POST /orders）
 * 依赖：jakarta.validation 校验注解；由 OrderService#create 处理
 */

package com.yuedong.product.domain.dto;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

/**
 * requestId 配合 sport_order.uk_request_id 唯一索引实现同用户下单幂等，重复提交直接返回首次创建的订单。
 */
@Data
public class OrderCreateDTO {
    @NotNull(message = "商品不能为空")
    private Long productId;
    @NotNull(message = "数量不能为空")
    @Min(value = 1, message = "数量至少为1")
    private Integer quantity = 1;
    private Long userCouponId;
    @NotBlank(message = "下单请求id不能为空")
    @jakarta.validation.constraints.Size(max = 64)
    private String requestId;
}
