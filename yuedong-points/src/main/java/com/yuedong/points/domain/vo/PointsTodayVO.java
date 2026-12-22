/*
 * 今日积分汇总 VO。
 * 职责：返回当前用户当日积分总量及按类型拆分的明细。
 * 所属层：vo。
 * 被谁调用：PointsService#queryToday 组装，经 PointsController#today 返回。
 * 依赖：PointsTypeStatVO。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

/** {@code totalPoints} 含负数调整；{@code items} 固定按运动/签到/调整三类返回。 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class PointsTodayVO {
    private Integer totalPoints;
    private List<PointsTypeStatVO> items;

    public int getSportNetPoints() {
        return items.stream().filter(i -> i.getType() == 1 || i.getType() == 4)
                .mapToInt(PointsTypeStatVO::getPoints).sum();
    }

    public int getSportRemainingCap() {
        int cap = items.stream().filter(i -> i.getType() == 1).mapToInt(PointsTypeStatVO::getMaxPoints)
                .findFirst().orElse(0);
        return Math.max(0, cap - getSportNetPoints());
    }
}
