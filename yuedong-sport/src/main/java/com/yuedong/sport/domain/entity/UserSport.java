/**
 * 文件说明：用户自定义运动实体（entity 层，对应 user_sport 表）。
 * 职责：保存用户自建的运动名称和图标，与系统运动类型解耦。
 * 被谁调用：UserSportMapper、UserSportService、SportService。
 * 依赖：无。
 */
package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 用户自定义运动实体。
 * 字段说明：id 自增主键；userId 所属用户；name 名称（同一用户下唯一）；
 * icon 图标；status 状态（1 启用、0 停用）；createTime 由数据库维护。
 */
@Data
@TableName("user_sport")
public class UserSport {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private String name;
    private String icon;
    private Integer status;
    private LocalDateTime createTime;
}
