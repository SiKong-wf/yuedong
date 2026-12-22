/*
 * 积分类型统计 VO。
 * 职责：展示某一积分类型在当日的累计值与上限，供前端画进度条。
 * 所属层：vo。
 * 被谁调用：PointsService#queryToday 组装（运动类型上限取配置值，其余类型为 0 表示不限）。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class PointsTypeStatVO {
    private Integer type;
    private String typeName;
    private Integer points;
    private Integer maxPoints;
}
