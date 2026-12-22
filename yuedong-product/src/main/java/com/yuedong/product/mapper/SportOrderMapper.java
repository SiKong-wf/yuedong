/*
 * 职责：sport_order 表数据访问层，提供行锁查询、取消标记写回与秒杀已购统计 SQL。
 * 所属层：mapper
 * 被谁调用：OrderService、SeckillService、SeckillOrderConsumer
 * 依赖：MyBatis-Plus BaseMapper、sport_order 表（uk_order_no、uk_request_id 唯一索引）、purchase_request 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.SportOrder;
import lombok.Data;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;

/**
 * uk_request_id 唯一索引保证同一下单请求仅落一条订单，uk_order_no 保证订单号唯一；
 * 状态条件更新由 Service 通过 LambdaUpdateWrapper 表达。
 */
public interface SportOrderMapper extends BaseMapper<SportOrder> {
    // 存量订单没有申请行，取消后也必须触发校准。
    @org.apache.ibatis.annotations.Insert("INSERT INTO purchase_request(id,kind,user_id,request_id,target_id,qty,state,dirty) "
            + "VALUES(#{id},'SALE',#{userId},COALESCE(#{requestId},CONCAT('legacy-',#{id})),#{seckillId},1,'CANCELLED',1) "
            + "ON DUPLICATE KEY UPDATE state='CANCELLED',dirty=1")
    void markCancelled(SportOrder order);

    @Select("SELECT * FROM sport_order WHERE id=#{id} FOR UPDATE")
    SportOrder lockById(@Param("id") Long id);

    /**
     * 统计某用户在某场秒杀活动中有效（未取消）的累计已购数量，作为 DB 限购兜底校验。
     */
    @Select("SELECT COALESCE(SUM(i.quantity), 0) "
            + "FROM sport_order o "
            + "JOIN sport_order_item i ON o.id = i.order_id "
            + "WHERE o.seckill_id = #{seckillId} AND o.user_id = #{userId} AND o.status <> 2")
    int sumUserBoughtInSeckill(@Param("seckillId") Long seckillId, @Param("userId") Long userId);

    /**
     * 汇总某场秒杀活动中全部用户的有效购买数量，用于校准重建 Redis 已购计数。
     */
    @Select("SELECT o.user_id AS userId, COALESCE(SUM(i.quantity), 0) AS quantity "
            + "FROM sport_order o "
            + "JOIN sport_order_item i ON o.id = i.order_id "
            + "WHERE o.seckill_id = #{seckillId} AND o.status <> 2 "
            + "GROUP BY o.user_id")
    List<UserBought> listUserBoughtInSeckill(@Param("seckillId") Long seckillId);

    @Data
    class UserBought {
        private Long userId;
        private Integer quantity;
    }
}
