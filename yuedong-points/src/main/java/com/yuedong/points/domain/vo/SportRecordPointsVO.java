/*
 * 单次运动积分 VO。
 * 职责：按运动记录 id 返回该次运动实际入账的积分，供前端精确展示。
 * 所属层：vo。
 * 被谁调用：PointsService#querySportPoints 组装，经 PointsController 返回。
 */
package com.yuedong.points.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.AllArgsConstructor;
import lombok.Data;

/**
 * 运动记录积分展示项。
 * 字段：recordId 运动记录 id（雪花 ID，序列化为字符串避免前端精度丢失）；points 该次实际入账积分（已含每日上限裁剪）。
 */
@Data
@AllArgsConstructor
public class SportRecordPointsVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long recordId;
    private Integer points;
}
