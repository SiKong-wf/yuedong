/*
 * 职责：sport_order_item 表数据访问层，仅使用 BaseMapper 通用 CRUD。
 * 所属层：mapper
 * 被谁调用：OrderService、SeckillService、SeckillOrderConsumer
 * 依赖：MyBatis-Plus BaseMapper、sport_order_item 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.SportOrderItem;

/** 明细保存下单时刻的商品名称、封面与单价快照，商品后续改价不影响历史订单展示。 */
public interface SportOrderItemMapper extends BaseMapper<SportOrderItem> {
}
