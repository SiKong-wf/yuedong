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

/**
 * {@code status}：0 未开始、1 进行中、2 已结束；自动创建时 {@code name} 为「yyyy年MM月赛季」。
 *
 * <p>按业务日期匹配非重叠区间，提前关闭当日优先选择新赛季。
 * 表上不设 create_time / update_time：起止日期本身已表达生效周期。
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
}
