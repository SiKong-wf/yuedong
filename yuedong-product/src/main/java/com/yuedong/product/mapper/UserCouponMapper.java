/*
 * 职责：user_coupon 表数据访问层，提供通用 CRUD 与按券模板聚合用户已领数量（用于 Redis 预热校准）。
 * 所属层：mapper
 * 被谁调用：CouponService（我的券分页、预热校准）、CouponReceiveConsumer（异步落库）、OrderService（核销与退还用户券）
 * 依赖：MyBatis-Plus BaseMapper、user_coupon 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.UserCoupon;
import lombok.Data;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;

/**
 * 用户优惠券 Mapper。
 *
 * <p>领券落库以预生成雪花主键 id 唯一约束兜底幂等；状态流转由 Service 通过 LambdaUpdateWrapper 完成。</p>
 */
public interface UserCouponMapper extends BaseMapper<UserCoupon> {

    /**
     * 汇总某张券模板下各用户的已领数量，用于预热/校准 Redis 已领计数 Hash。
     */
    @Select("SELECT user_id AS userId, COUNT(*) AS count "
            + "FROM user_coupon WHERE coupon_id = #{couponId} GROUP BY user_id")
    List<UserReceived> listUserReceivedCounts(@Param("couponId") Long couponId);

    @Data
    class UserReceived {
        private Long userId;
        private Integer count;
    }
}
