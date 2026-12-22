/*
 * 赛季积分聚合结果 VO。
 * 职责：承载「某赛季每位用户的总积分」查询结果，供榜单重建、批量补偿、降级分页与归档使用。
 * 所属层：vo。
 * 被谁调用：UserSeasonPointsMapper、PointsRecordMapper#sumPointsBySeason、BoardService、BoardArchiveService。
 * 依赖：无（仅两个字段的投影对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class UserPointsSumVO {
    private Long userId;
    private Integer total;
}
