/*
 * 赛季积分聚合结果 VO。
 * 职责：承载「某赛季每位用户的总积分」聚合查询结果，供榜单重建使用。
 * 所属层：vo。
 * 被谁调用：PointsRecordMapper#sumPointsBySeason、BoardService#doRebuildCurrentSeason。
 * 依赖：无（仅两个字段的投影对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 用户赛季积分合计。
 *
 * <p>字段说明：userId 用户 id；total 该赛季净积分（正负流水相加，已由 SQL 的 HAVING 过滤掉 0）。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class UserPointsSumVO {
    private Long userId;
    private Integer total;
}
