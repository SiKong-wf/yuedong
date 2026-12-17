/**
 * 文件说明：运动记录视图（vo 层）。
 * 职责：向前端返回记录详情，补充我的运动名称并统一时间格式。
 * 被谁调用：SportService.toVO 组装，经 SportController、AdminSportController 返回。
 * 依赖：Jackson 时间格式注解。
 */
package com.yuedong.sport.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动记录视图。
 * 字段：id、userId、userSportId、sportName（用户自建运动名称）、
 * duration 时长（秒）、submitTime 提交时间。
 * 注意：id 为雪花 ID，超出 JS Number 安全范围，序列化为字符串避免前端精度丢失。
 */
@Data
public class SportRecordVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long userId;
    private Long userSportId;
    private String sportName;
    private Integer duration;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime submitTime;
}
