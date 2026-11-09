/*
 * 积分流水分页查询参数 DTO。
 * 职责：承载积分流水接口的分页与类型筛选条件。
 * 所属层：dto。
 * 被谁调用：PointsController#page 绑定查询串后传给 PointsService#queryPage。
 * 依赖：公共 PageQuery（提供 pageNo/pageSize 及默认值、上限裁剪）。
 */
package com.yuedong.points.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 积分流水查询条件。
 *
 * <p>{@code type} 为积分类型（1 运动、2 签到、3 连续签到奖励、4 调整），为空表示不限；
 * 用户维度不在此传参，固定取当前登录用户。
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class PointsPageQuery extends PageQuery {
    private Integer type;
}
