/*
 * 职责：我的优惠券分页查询参数，仅增加按使用状态筛选。
 * 所属层：dto（入参对象）
 * 被谁调用：UserCouponController（GET /user-coupons/page）
 * 依赖：yuedong-common 的 PageQuery；用户 id 从网关透传的 UserContext 取，不由入参传入
 */

package com.yuedong.product.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 我的优惠券查询条件。
 *
 * <p>字段含义：status 券状态（1 未使用 / 2 已使用 / 3 已过期），为空表示不筛选。</p>
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class UserCouponQuery extends PageQuery {
    private Integer status;
}
