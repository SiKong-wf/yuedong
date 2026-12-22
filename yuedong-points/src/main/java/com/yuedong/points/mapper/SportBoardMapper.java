/*
 * 赛季榜单归档 Mapper。
 * 职责：提供 sport_board 的基础 CRUD，无自定义 SQL。
 * 所属层：mapper。
 * 被谁调用：BoardArchiveService（写入归档）、BoardService（已归档赛季查询）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.SportBoard;

/** 表上 {@code uk_season_user(season_id, user_id)} 唯一，同一用户在同一赛季只有一条归档。 */
public interface SportBoardMapper extends BaseMapper<SportBoard> {
}
