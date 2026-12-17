/*
 * 职责：用户秒杀抢购请求参数 DTO。
 * 所属层：dto
 * 被谁调用：SeckillController -> SeckillService
 */
package com.yuedong.product.domain.dto;

import jakarta.validation.constraints.Min;
import lombok.Data;

/**
 * 秒杀抢购入参。
 */
@Data
public class SeckillOrderDTO {

    @Min(value = 1, message = "购买数量至少为1")
    private Integer quantity = 1;

    @jakarta.validation.constraints.Size(max = 64)
    private String requestId;
}
