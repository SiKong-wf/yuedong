/*
 * 积分流水行 VO。
 * 职责：向用户展示单笔积分变动，屏蔽业务键、赛季、运动记录等内部字段。
 * 所属层：vo。
 * 被谁调用：PointsService#toVO 组装，经 PointsController 分页返回。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 积分流水展示项。
 *
 * <p>字段说明：id 流水 id；pointsType 类型码、pointsTypeName 类型中文名；
 * points 积分（负数为扣回）；bizDate 业务日期（yyyy-MM-dd）；
 * remark 备注；createTime 创建时间（序列化为 yyyy-MM-dd HH:mm:ss）。
 */
@Data
public class PointsRecordVO {
    private Long id;
    private Integer pointsType;
    private String pointsTypeName;
    private Integer points;
    private LocalDate bizDate;
    private String remark;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
}
