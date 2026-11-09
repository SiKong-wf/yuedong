/*
 * 职责：我的订单分页查询参数，仅增加按订单状态筛选。
 * 所属层：dto（入参对象）
 * 被谁调用：OrderController（GET /orders/page）
 * 依赖：yuedong-common 的 PageQuery；用户 id 取自 UserContext，不由入参传入
 */

package com.yuedong.product.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 我的订单查询条件。
 *
 * <p>字段含义：status 订单状态（0 待支付 / 1 已支付 / 2 已取消 / 3 已完成 / 4 已退款），为空表示不筛选。</p>
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class OrderQuery extends PageQuery {
    private Integer status;
}
