/*
 * 职责：seckill_product 表实体，描述限时限量秒杀活动商品及独立库存池。
 * 所属层：entity（数据实体）
 * 被谁调用：SeckillProductMapper、SeckillService、SeckillOrderConsumer、OrderService
 * 依赖：seckill_product 表；金额单位为分
 */
package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 秒杀活动商品实体。
 *
 * <p>独立于普通商品库存池，避免秒杀大并发影响日常商城交易；
 * status：0 未上线 / 1 进行中 / 2 已结束。</p>
 */
@Data
@TableName("seckill_product")
public class SeckillProduct {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long productId;
    private Integer seckillPrice;
    private Integer totalStock;
    private Integer availableStock;
    private Integer perUserLimit;
    private LocalDateTime startTime;
    private LocalDateTime endTime;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
