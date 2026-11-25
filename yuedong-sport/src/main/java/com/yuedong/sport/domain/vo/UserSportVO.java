/**
 * 文件说明：用户自定义运动视图（vo 层）。
 * 职责：向前端返回“我的运动”列表，不暴露 userId 等内部字段。
 * 被谁调用：UserSportService 组装，经 UserSportController 返回。
 * 依赖：Jackson 时间格式注解。
 */
package com.yuedong.sport.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 用户自定义运动视图。
 * 字段：id、name、icon、status（1 启用、0 停用）、createTime。
 */
@Data
public class UserSportVO {
    private Long id;
    private String name;
    private String icon;
    private Integer status;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
}
