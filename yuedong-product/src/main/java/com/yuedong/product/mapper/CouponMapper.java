/*
 * 职责：coupon 表数据访问层，提供发放数量、核销数量的原子累加/回退 SQL。
 * 所属层：mapper
 * 被谁调用：CouponService（领券时占用发放名额）、OrderService（下单核销、取消订单回退核销数）
 * 依赖：MyBatis-Plus BaseMapper、coupon 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.Coupon;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

/**
 * 优惠券 Mapper。
 *
 * <p>发放数量与核销数量均通过单条 UPDATE 原子自增/自减，用数据库行锁替代应用层计数，
 * 避免并发领券超发。</p>
 */
public interface CouponMapper extends BaseMapper<Coupon> {

    /**
     * 占用一个发放名额（领券时调用）。
     *
     * <p>WHERE 要求 status = 2（发放中）且 issue_num &lt; total_num，返回 0 表示已领完或未在发放中，
     * 调用方据此抛“优惠券已领完”。</p>
     *
     * @return 影响行数，1 成功，0 名额不足
     */
    @Update("UPDATE coupon SET issue_num = issue_num + 1 " +
            "WHERE id = #{id} AND status = 2 AND issue_num < total_num")
    int incrIssueNum(@Param("id") Long id);

    /**
     * 累加核销数量（下单使用优惠券时调用）。
     */
    @Update("UPDATE coupon SET used_num = used_num + #{amount} WHERE id = #{id}")
    int incrUsedNum(@Param("id") Long id, @Param("amount") int amount);

    /**
     * 回退核销数量（取消订单退还优惠券时调用）。
     *
     * <p>WHERE 带 used_num &gt;= amount，保证计数不会被减成负数。</p>
     *
     * @return 影响行数，0 表示计数不足未回退
     */
    @Update("UPDATE coupon SET used_num = used_num - #{amount} WHERE id = #{id} AND used_num >= #{amount}")
    int decrUsedNum(@Param("id") Long id, @Param("amount") int amount);
}
