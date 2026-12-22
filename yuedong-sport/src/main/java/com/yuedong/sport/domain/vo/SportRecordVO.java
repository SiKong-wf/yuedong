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
 * duration 单位为秒；id/userId 为雪花 ID，超出 JS 安全整数范围，序列化为字符串避免精度丢失。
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
