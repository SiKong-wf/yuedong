/*
 * 赛季实体。
 * 职责：映射 sport_season 表，定义积分与榜单的统计周期。
 * 所属层：entity。
 * 被谁调用：SeasonService、BoardService（按赛季读写 ZSet）、AdminSeasonController（管理端直接返回）。
 * 依赖：MySQL 表 sport_season（uk_name 唯一索引）。
 */
package com.yuedong.points.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 赛季。
 *
 * <p>字段说明：id 主键；name 赛季名称（唯一，自动创建时为「yyyy年MM月赛季」）；
 * beginDate/endDate 起止日期；status 状态（0 未开始、1 进行中、2 已结束）；
 * createTime/updateTime 由数据库默认值与自动更新维护。
 * 约束：同时可有多个 status=1 的赛季，取 id 最大者为「当前赛季」。
 */
@Data
@TableName("sport_season")
public class Season {
    @TableId(type = IdType.AUTO)
    private Integer id;
    private String name;
    private LocalDate beginDate;
    private LocalDate endDate;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
