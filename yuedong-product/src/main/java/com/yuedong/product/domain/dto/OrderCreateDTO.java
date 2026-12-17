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
 * 创建订单入参。
 *
 * <p>字段含义：productId 商品 id；quantity 数量，默认 1；userCouponId 使用的用户券 id，
 * 可为空；requestId 客户端下单请求号。</p>
 *
 * <p>关键约束：requestId 必填，同一用户重复提交相同 requestId 时直接返回首次创建的订单，
 * 依赖 sport_order 的 uk_request_id 唯一索引兜底。</p>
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
