/**
 * 文件说明：运动类型实体（entity 层，对应 sport_type 表）。
 * 职责：提供运动类型字典（跑步、骑行等）及展示信息。
 * 被谁调用：SportTypeMapper、SportService。
 * 依赖：无。
 */
package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动类型实体。
 * 字段说明：id 由种子数据指定（IdType.INPUT，不自增）；code 类型编码（唯一索引 uk_code）；
 * name 名称；unit 默认计量单位（KM/MIN）；icon 图标；sort 排序值；
 * status 状态（1 启用、0 停用）；createTime/updateTime 由数据库维护。
 */
@Data
@TableName("sport_type")
public class SportType {
    @TableId(type = IdType.INPUT)
    private Integer id;
    private String code;
    private String name;
    private String unit;
    private String icon;
    private Integer sort;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
