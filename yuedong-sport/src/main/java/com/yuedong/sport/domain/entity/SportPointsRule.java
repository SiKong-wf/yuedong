/**
 * 文件说明：运动积分规则实体（entity 层，对应 sport_points_rule 表）。
 * 职责：承载每种运动类型的计分参数，供积分计算与管理端维护。
 * 被谁调用：SportPointsRuleMapper、SportService、PointsCalculator。
 * 依赖：无。
 */
package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 积分规则实体。
 * 字段说明：id 自增主键；sportType 运动类型（唯一索引 uk_sport_type，一种类型仅一条规则）；
 * unitValue 每多少个单位计一次分；unit 计量单位（KM/MIN）；pointsPerUnit 每单位积分；
 * singleCap 单次积分上限（0 表示不限）；dailyCap 每日积分上限（0 表示不限）；
 * status 状态（1 启用、0 停用）；createTime/updateTime 由数据库维护。
 */
@Data
@TableName("sport_points_rule")
public class SportPointsRule {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Integer sportType;
    private Integer unitValue;
    private String unit;
    private Integer pointsPerUnit;
    private Integer singleCap;
    private Integer dailyCap;
    private Integer status;
    private String remark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
