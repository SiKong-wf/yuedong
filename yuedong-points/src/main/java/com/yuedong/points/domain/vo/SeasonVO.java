/*
 * 赛季展示 VO。
 * 职责：给前端赛季切换列表使用的轻量赛季信息，避免暴露创建/更新时间。
 * 所属层：vo。
 * 被谁调用：BoardService#seasons 组装，经 BoardController#seasons 返回。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import lombok.Data;

import java.time.LocalDate;

/**
 * 赛季列表项。
 *
 * <p>字段说明：id 赛季 id；name 名称；beginDate/endDate 起止日期；
 * status 状态（0 未开始、1 进行中、2 已结束），前端据此禁用已结束赛季的写操作。
 */
@Data
public class SeasonVO {
    private Integer id;
    private String name;
    private LocalDate beginDate;
    private LocalDate endDate;
    private Integer status;
}
