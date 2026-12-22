/*
 * 职责：订单返回体，包含金额、状态、时间与商品明细。
 * 所属层：vo（出参对象）
 * 被谁调用：OrderController（下单、支付、取消后刷新、订单分页、订单详情）、SeckillController（秒杀结果轮询）
 * 依赖：由 OrderService / SeckillService 从 SportOrder 与 sport_order_item 组装
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;
import java.util.List;

/**
 * totalAmount、discountAmount、payAmount 单位均为分；seckillId 非空表示秒杀订单；
 * status：0 待支付 / 1 已支付 / 2 已取消 / 3 已完成 / 4 已退款。
 */
@Data
public class OrderVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    private String orderNo;
    private Integer totalAmount;
    private Integer discountAmount;
    private Integer payAmount;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long seckillId;
    private Integer status;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime payTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime expireAt;
    private List<OrderItemVO> items;
}
