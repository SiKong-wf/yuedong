/*
 * 职责：秒杀活动展示 VO，合并秒杀配置、原商品信息和实时余量。
 * 所属层：vo
 * 被谁调用：SeckillService -> SeckillController / AdminSeckillController
 */
package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * originalPrice、seckillPrice 单位均为分；status：0 未上线 / 1 进行中 / 2 已结束；myBought 仅已登录时填充。
 */
@Data
public class SeckillProductVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long productId;
    private String productName;
    private String coverUrl;
    private Integer originalPrice;
    private Integer seckillPrice;
    private Integer totalStock;
    private Integer availableStock;
    private Integer perUserLimit;
    private LocalDateTime startTime;
    private LocalDateTime endTime;
    private Integer status;
    private Integer myBought;
}
