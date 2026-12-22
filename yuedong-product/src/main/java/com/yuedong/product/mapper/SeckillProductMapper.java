/*
 * 职责：seckill_product 表数据访问层，提供原子扣减与回补秒杀库存 SQL。
 * 所属层：mapper
 * 被谁调用：SeckillService、SeckillOrderConsumer、OrderService
 * 依赖：MyBatis-Plus BaseMapper、seckill_product 表
 */
package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.SeckillProduct;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

public interface SeckillProductMapper extends BaseMapper<SeckillProduct> {

    /** 原子扣减秒杀剩余库存，作为 MQ 消费落库的防超卖底线；返回 0 表示库存不足或非进行中。 */
    @Update("UPDATE seckill_product SET available_stock = available_stock - #{quantity} "
            + "WHERE id = #{id} AND status = 1 AND available_stock >= #{quantity}")
    int decrStock(@Param("id") Long id, @Param("quantity") int quantity);

    /** 回补秒杀剩余库存（取消订单或超时关单时调用，上限不超过总库存）。 */
    @Update("UPDATE seckill_product SET available_stock = LEAST(total_stock, available_stock + #{quantity}) "
            + "WHERE id = #{id}")
    int incrStock(@Param("id") Long id, @Param("quantity") int quantity);
}
