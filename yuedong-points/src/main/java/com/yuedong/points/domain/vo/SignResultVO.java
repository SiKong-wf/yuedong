/*
 * 签到结果 VO。
 * 职责：返回本次签到的连续天数、基础分、奖励分与合计分，供前端做结果动效与提示。
 * 所属层：vo。
 * 被谁调用：SignService#sign 组装，经 SignController#sign 返回。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class SignResultVO {
    private Integer signDays;
    private Integer signPoints;
    private Integer rewardPoints;
    private Integer totalPoints;
}
