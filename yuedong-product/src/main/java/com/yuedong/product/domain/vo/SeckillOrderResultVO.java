/*
 * 职责：秒杀排队结果轮询 VO，支持 QUEUING / CREATED / FAILED 三种状态透出。
 * 所属层：vo
 * 被谁调用：SeckillService -> SeckillController
 */
package com.yuedong.product.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 秒杀订单状态轮询结果。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class SeckillOrderResultVO {
    private String status;
    private OrderVO order;
    private String failReason;

    public SeckillOrderResultVO(String status, OrderVO order) {
        this(status, order, null);
    }

    public static SeckillOrderResultVO failed(String failReason) {
        return new SeckillOrderResultVO("FAILED", null, failReason);
    }
}
