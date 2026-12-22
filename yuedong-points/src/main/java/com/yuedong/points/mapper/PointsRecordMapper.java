/*
 * 积分流水 Mapper。
 * 职责：提供 sport_points_record 的基础 CRUD、按日/按赛季聚合查询，以及 board_refresh 榜单补偿队列读写。
 * 所属层：mapper。
 * 被谁调用：PointsService（流水读写与今日汇总）、BoardService（board_refresh 补偿队列）。
 * 依赖：MyBatis-Plus BaseMapper、MyBatis @Select。
 */
package com.yuedong.points.mapper;

import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Delete;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.PointsRecord;
import com.yuedong.points.domain.vo.PointsTypeSumVO;
import com.yuedong.points.domain.vo.UserPointsSumVO;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.time.LocalDate;
import java.util.List;

/**
 * 表上存在唯一索引 {@code uk_user_biz(user_id, biz_key)}，插入重复业务键会抛
 * {@code DuplicateKeyException}，业务层依赖该异常实现幂等兜底，不要在此层吞掉。
 */
public interface PointsRecordMapper extends BaseMapper<PointsRecord> {

    record Refresh(Integer seasonId, Long userId, String version) {}

    @Insert("INSERT INTO board_refresh(season_id,user_id,version) VALUES(#{sid},#{uid},UUID()) "
            + "ON DUPLICATE KEY UPDATE version=UUID()")
    void queueRefresh(@Param("sid") Integer seasonId, @Param("uid") Long userId);

    @Select("SELECT season_id,user_id,version FROM board_refresh ORDER BY updated_at LIMIT 200")
    List<Refresh> pendingRefreshes();

    @Delete("DELETE FROM board_refresh WHERE season_id=#{seasonId} AND user_id=#{userId} AND version=#{version}")
    int acknowledge(Refresh row);


    /**
     * 按用户聚合某赛季净积分。榜单重建/降级已改读 {@code user_season_points}，此查询仅供升级回填与人工对账。
     *
     * <p>{@code HAVING SUM(points) <> 0} 过滤正负相抵为 0 的用户；原覆盖索引 {@code idx_season_user_points}
     * 已移除（写路径已同事务维护 {@code user_season_points}），本查询可能走 {@code idx_season_type} 或全表扫描，
     * 建议仅在低峰期人工执行。
     */
    @Select("SELECT user_id AS userId, SUM(points) AS total "
            + "FROM sport_points_record "
            + "WHERE season_id = #{seasonId} "
            + "GROUP BY user_id "
            + "HAVING SUM(points) <> 0")
    List<UserPointsSumVO> sumPointsBySeason(@Param("seasonId") Integer seasonId);

    /**
     * 按积分类型聚合某用户某日净积分，依赖覆盖索引 {@code idx_user_date_type_points(user_id, biz_date, points_type, points)}
     * 下推聚合，无需回表。
     */
    @Select("SELECT points_type AS pointsType, SUM(points) AS total "
            + "FROM sport_points_record "
            + "WHERE user_id = #{userId} AND biz_date = #{bizDate} "
            + "GROUP BY points_type")
    List<PointsTypeSumVO> sumPointsByType(@Param("userId") Long userId,
                                          @Param("bizDate") LocalDate bizDate);
}
