/**
 * 文件说明：运动记录视图（vo 层）。
 * 职责：向前端返回记录详情，补充运动类型名称并统一时间格式。
 * 被谁调用：SportService.toVO 组装，经 SportController、AdminSportController 返回。
 * 依赖：Jackson 时间格式注解。
 */
package com.yuedong.sport.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动记录视图。
 * 字段：id、userId、sportType、sportTypeName（类型名称，由类型字典补齐）、
 * distance 距离（米）、duration 时长（秒）、calories 卡路里、points 原始积分、
 * clientRecordNo 幂等号、startTime/endTime 运动起止时间、status 状态、remark 备注、
 * createTime 创建时间；时间字段统一输出 yyyy-MM-dd HH:mm:ss。
 */
@Data
public class SportRecordVO {
    private Long id;
    private Long userId;
    private Integer sportType;
    private String sportTypeName;
    private Integer distance;
    private Integer duration;
    private Integer calories;
    private Integer points;
    private String clientRecordNo;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime startTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime endTime;
    private Integer status;
    private String remark;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
}
