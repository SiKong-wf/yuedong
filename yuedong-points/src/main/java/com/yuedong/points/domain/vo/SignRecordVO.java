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

/** {@code signedDays} 为 1 起升序日期；{@code continuousDays} 为截至该月最后一次签到的连续天数（该月无签到时为 0）。 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class SignRecordVO {
    private String month;
    private List<Integer> signedDays;
    private Integer continuousDays;
}
