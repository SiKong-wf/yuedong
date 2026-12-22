/*
 * 赛季 Mapper。
 * 职责：提供 sport_season 的基础 CRUD 及赛季日历串行锁查询。
 * 所属层：mapper。
 * 被谁调用：SeasonService、BoardArchiveService。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.Season;

/**
 * 表上 {@code uk_name} 唯一索引防止并发创建同名赛季，插入冲突由业务层转换为业务异常。
 */
public interface SeasonMapper extends BaseMapper<Season> {
    /** 锁住 season_calendar 哨兵行，串行化新建/关闭/自动补建赛季，避免日期区间重叠。 */
    @org.apache.ibatis.annotations.Select("SELECT id FROM season_calendar WHERE id=1 FOR UPDATE")
    int lockCalendar();
}
