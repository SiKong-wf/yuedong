/*
 * 职责：sport_order 表数据访问层，仅使用 BaseMapper 通用 CRUD。
 * 所属层：mapper
 * 被谁调用：OrderService（下单、支付、取消、超时关单、订单分页）
 * 依赖：MyBatis-Plus BaseMapper、sport_order 表（uk_order_no、uk_request_id 唯一索引）
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.SportOrder;

/**
 * 运动商品订单 Mapper。
 *
 * <p>表上 uk_request_id 唯一索引保证同一下单请求只会落一条订单，
 * uk_order_no 保证订单号唯一；状态条件更新由 Service 用 LambdaUpdateWrapper 表达。</p>
 */
public interface SportOrderMapper extends BaseMapper<SportOrder> {
}
