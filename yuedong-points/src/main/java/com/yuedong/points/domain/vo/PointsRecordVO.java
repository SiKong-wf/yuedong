/*
 * 积分流水行 VO。
 * 职责：向用户展示单笔积分变动，屏蔽业务键、赛季、用户 id 等内部字段。
 * 所属层：vo。
 * 被谁调用：PointsService#toVO 组装，经 PointsController 分页返回。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

/** {@code points} 为负数表示扣回；{@code sportRecordId} / {@code userSportId} 在签到流水为空。 */
@Data
public class PointsRecordVO {
    private Long id;
    private Integer pointsType;
    private String pointsTypeName;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long sportRecordId;
    private Long userSportId;
    private Integer points;
    private LocalDate bizDate;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
}
