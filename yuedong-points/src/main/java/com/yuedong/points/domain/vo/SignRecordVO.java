/*
 * 签到日历 VO。
 * 职责：返回某月已签到日期与当前连续签到天数，供前端绘制签到日历。
 * 所属层：vo。
 * 被谁调用：SignService#query 组装，经 SignController#query 返回。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

/**
 * 签到日历返回体。
 *
 * <p>字段说明：month 查询月份（yyyy-MM）；signedDays 已签到日期列表（1 起、升序）；
 * continuousDays 截至该月的连续签到天数（最近一次签到不在该月时为 0）。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class SignRecordVO {
    private String month;
    private List<Integer> signedDays;
    private Integer continuousDays;
}
