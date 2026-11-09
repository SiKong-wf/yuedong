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

/**
 * 签到结果。
 *
 * <p>字段说明：signDays 连续签到天数（含当天）；signPoints 基础签到分（固定 1）；
 * rewardPoints 连续签到阶梯奖励；totalPoints 本次合计积分（基础分 + 奖励）。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class SignResultVO {
    private Integer signDays;
    private Integer signPoints;
    private Integer rewardPoints;
    private Integer totalPoints;
}
