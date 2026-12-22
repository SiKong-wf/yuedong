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

/** {@code recordId} 为雪花 ID，序列化为字符串防前端精度丢失；{@code points} 为每日上限裁剪后的实际入账分。 */
@Data
@AllArgsConstructor
public class SportRecordPointsVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long recordId;
    private Integer points;
}
