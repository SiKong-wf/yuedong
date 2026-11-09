/*
 * 职责：user_coupon 表数据访问层，仅使用 BaseMapper 通用 CRUD。
 * 所属层：mapper
 * 被谁调用：CouponService（我的券分页、领券校验限额）、OrderService（核销与退还用户券）
 * 依赖：MyBatis-Plus BaseMapper、user_coupon 表（request_id 上有唯一索引）
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.UserCoupon;

/**
 * 用户优惠券 Mapper。
 *
 * <p>user_coupon.request_id 建有唯一索引 uk_request_id，是领券幂等的最后一道防线；
 * 本接口不额外封装 SQL，状态流转由 Service 通过 updateById / LambdaUpdateWrapper 完成。</p>
 */
public interface UserCouponMapper extends BaseMapper<UserCoupon> {
}
