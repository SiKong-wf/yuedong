/*
 * 按积分类型的日聚合结果 VO。
 * 职责：承载「某用户某天、每种积分类型各得多少分」的聚合结果，供今日积分汇总使用。
 * 所属层：vo。
 * 被谁调用：PointsRecordMapper#sumPointsByType、PointsService#queryToday。
 * 依赖：无（两个字段的投影对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 单种积分类型的当日合计。
 *
 * <p>字段说明：pointsType 类型码（1 运动、2 签到、4 调整）；total 该类型当日净积分。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class PointsTypeSumVO {
    private Integer pointsType;
    private Integer total;
}
