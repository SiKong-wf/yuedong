/*
 * 赛季榜单归档 Mapper。
 * 职责：提供 sport_board 的基础 CRUD，无自定义 SQL。
 * 所属层：mapper。
 * 被谁调用：BoardArchiveService（继承 ServiceImpl 后经由 baseMapper 使用）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.SportBoard;

/**
 * 赛季榜单归档数据访问接口，由 {@code @MapperScan} 注册为代理 Bean。
 *
 * <p>约束：表上 {@code uk_season_user(season_id, user_id)} 唯一，一个用户在同一个赛季只有一条归档。
 */
public interface SportBoardMapper extends BaseMapper<SportBoard> {
}
