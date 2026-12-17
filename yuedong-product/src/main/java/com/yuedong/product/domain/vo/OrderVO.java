/*
 * 职责：订单返回体，包含金额、状态、时间与商品明细。
 * 所属层：vo（出参对象）
 * 被谁调用：OrderController（下单、支付、取消后刷新、订单分页、订单详情）
 * 依赖：由 OrderService#toVO 从 SportOrder 与 sport_order_item 组装
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;
import java.util.List;

/**
 * 订单展示对象。
 *
 * <p>字段含义：id 订单主键；orderNo 对外订单号；totalAmount 商品总额；discountAmount 优惠金额；
 * payAmount 实付金额；status 状态（0 待支付 / 1 已支付 / 2 已取消 / 3 已完成 / 4 已退款）；
 * createTime 下单时间；payTime 支付时间；items 商品明细列表。</p>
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
