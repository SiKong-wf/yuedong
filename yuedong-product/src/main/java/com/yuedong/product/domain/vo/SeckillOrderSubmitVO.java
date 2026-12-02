/*
 * 职责：秒杀下单提交响应 VO，返回预生成订单 id 与排队状态。
 * 所属层：vo
 * 被谁调用：SeckillService -> SeckillController
 */
package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 秒杀提交结果。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class SeckillOrderSubmitVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long orderId;
    private String status;
}
