/*
 * 职责：coupon 表数据访问层，提供发放数量、核销数量的原子累加/回退 SQL。
 * 所属层：mapper
 * 被谁调用：CouponService、CouponReceiveConsumer（领券落库占用名额）、OrderService（下单核销、取消退还）
 * 依赖：MyBatis-Plus BaseMapper、coupon 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.Coupon;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

/**
 * 发放数量与核销数量均通过单条 UPDATE 原子增减，用数据库行锁替代应用层计数，防止并发超发。
 */
public interface CouponMapper extends BaseMapper<Coupon> {

    /**
     * 原子占用一个发放名额；WHERE 要求 status = 2 且 issue_num &lt; total_num，返回 0 表示已领完或非发放中。
     */
    @Update("UPDATE coupon SET issue_num = issue_num + 1 " +
            "WHERE id = #{id} AND status = 2 AND issue_num < total_num")
    int incrIssueNum(@Param("id") Long id);

    @Update("UPDATE coupon SET used_num = used_num + #{amount} WHERE id = #{id}")
    int incrUsedNum(@Param("id") Long id, @Param("amount") int amount);

    /**
     * 回退核销数量；WHERE 带 used_num &gt;= amount 防止计数减为负数，返回 0 表示未回退。
     */
    @Update("UPDATE coupon SET used_num = used_num - #{amount} WHERE id = #{id} AND used_num >= #{amount}")
    int decrUsedNum(@Param("id") Long id, @Param("amount") int amount);
}
