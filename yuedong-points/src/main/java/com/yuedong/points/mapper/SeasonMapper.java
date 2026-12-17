/*
 * 赛季 Mapper。
 * 职责：提供 sport_season 的基础 CRUD，无自定义 SQL。
 * 所属层：mapper。
 * 被谁调用：SeasonService（继承 ServiceImpl 后使用）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.Season;

/**
 * 赛季数据访问接口。
 *
 * <p>约束：表上 {@code uk_name} 唯一索引是并发创建同名赛季的唯一保障，插入冲突由业务层转换为业务异常。
 */
public interface SeasonMapper extends BaseMapper<Season> {
    @org.apache.ibatis.annotations.Select("SELECT id FROM season_calendar WHERE id=1 FOR UPDATE")
    int lockCalendar();
}
