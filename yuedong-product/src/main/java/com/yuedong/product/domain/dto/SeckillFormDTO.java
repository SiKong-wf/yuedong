/*
 * 职责：管理端创建/维护秒杀活动的表单入参 DTO。
 * 所属层：dto
 * 被谁调用：AdminSeckillController -> SeckillService
 */
package com.yuedong.product.domain.dto;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 秒杀活动创建入参。
 */
@Data
public class SeckillFormDTO {

    @NotNull(message = "关联商品不能为空")
    private Long productId;

    @NotNull(message = "秒杀价不能为空")
    @Min(value = 1, message = "秒杀价必须大于0分")
    private Integer seckillPrice;

    @NotNull(message = "秒杀总库存不能为空")
    @Min(value = 1, message = "秒杀总库存必须大于0")
    private Integer totalStock;

    @NotNull(message = "每人限购数量不能为空")
    @Min(value = 1, message = "每人限购数量至少为1")
    private Integer perUserLimit;

    @NotNull(message = "开始时间不能为空")
    private LocalDateTime startTime;

    @NotNull(message = "结束时间不能为空")
    private LocalDateTime endTime;
}
