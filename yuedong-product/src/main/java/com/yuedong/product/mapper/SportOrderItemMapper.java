/*
 * 职责：sport_order_item 表数据访问层，仅使用 BaseMapper 通用 CRUD。
 * 所属层：mapper
 * 被谁调用：OrderService（写入订单明细、按订单查询明细、取消时回补库存）
 * 依赖：MyBatis-Plus BaseMapper、sport_order_item 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.SportOrderItem;

/**
 * 订单明细 Mapper。
 *
 * <p>明细中保存的是下单时刻的商品名称、封面与单价快照，商品后续改价不影响历史订单展示。</p>
 */
public interface SportOrderItemMapper extends BaseMapper<SportOrderItem> {
}
