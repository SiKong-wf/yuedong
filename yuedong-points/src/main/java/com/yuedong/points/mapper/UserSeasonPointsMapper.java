/*
 * 用户赛季积分汇总 Mapper。
 * 职责：维护 user_season_points 汇总表，支持同事务增量累加、批量查分、游标分批重建、归档 TopN 与降级分页读。
 * 所属层：mapper。
 * 被谁调用：PointsService（记流水同事务增量维护）、BoardService（批量刷榜/游标重建/降级分页/个人查分）、BoardArchiveService（TopN 归档）。
 * 依赖：user_season_points 表（PK(season_id, user_id), idx_season_rank(season_id, points DESC, user_id ASC)）。
 */
package com.yuedong.points.mapper;

import com.yuedong.points.domain.vo.UserPointsSumVO;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;

/**
 * 赛季积分汇总数据访问接口。
 *
 * <p>每人每赛季仅占一行，避免高并发与大数据量下反复对 {@code sport_points_record} 做全量 {@code GROUP BY}。</p>
 */
public interface UserSeasonPointsMapper {

    /**
     * 同事务增量维护用户赛季净积分（支持正数加分与负数冲正）。
     */
    @Insert("INSERT INTO user_season_points (season_id, user_id, points) "
            + "VALUES (#{seasonId}, #{userId}, #{delta}) "
            + "ON DUPLICATE KEY UPDATE points = points + VALUES(points)")
    void addPoints(@Param("seasonId") Integer seasonId,
                   @Param("userId") Long userId,
                   @Param("delta") int delta);

    /**
     * 查询单个用户在指定赛季的净积分（主键点查）。
     */
    @Select("SELECT COALESCE(points, 0) "
            + "FROM user_season_points "
            + "WHERE season_id = #{seasonId} AND user_id = #{userId}")
    Integer findPoints(@Param("seasonId") Integer seasonId,
                       @Param("userId") Long userId);

    /**
     * 批量查询指定用户列表在某赛季的净积分，供 board_refresh 批量刷新使用。
     */
    @Select({
            "<script>",
            "SELECT user_id AS userId, points AS total",
            "FROM user_season_points",
            "WHERE season_id = #{seasonId} AND user_id IN",
            "<foreach collection='userIds' item='uid' open='(' separator=',' close=')'>",
            "  #{uid}",
            "</foreach>",
            "</script>"
    })
    List<UserPointsSumVO> listByUsers(@Param("seasonId") Integer seasonId,
                                      @Param("userIds") List<Long> userIds);

    /**
     * 游标分批扫描某赛季全部非零积分用户，供 Redis ZSet 增量重建使用（无 GROUP BY，不一次性加载全表到 JVM）。
     */
    @Select("SELECT user_id AS userId, points AS total "
            + "FROM user_season_points "
            + "WHERE season_id = #{seasonId} AND user_id > #{afterUserId} AND points <> 0 "
            + "ORDER BY user_id ASC "
            + "LIMIT #{limit}")
    List<UserPointsSumVO> listBatchForRebuild(@Param("seasonId") Integer seasonId,
                                              @Param("afterUserId") long afterUserId,
                                              @Param("limit") int limit);

    /**
     * 统计某赛季有效上榜人数（净积分非零）。
     */
    @Select("SELECT COUNT(*) "
            + "FROM user_season_points "
            + "WHERE season_id = #{seasonId} AND points <> 0")
    long countRankedUsers(@Param("seasonId") Integer seasonId);

    /**
     * 按「积分倒序、同分按 userId 升序」分页查询赛季榜单，供 Redis 异常降级使用。
     */
    @Select("SELECT user_id AS userId, points AS total "
            + "FROM user_season_points "
            + "WHERE season_id = #{seasonId} AND points <> 0 "
            + "ORDER BY points DESC, user_id ASC "
            + "LIMIT #{offset}, #{limit}")
    List<UserPointsSumVO> listPageBySeason(@Param("seasonId") Integer seasonId,
                                           @Param("offset") long offset,
                                           @Param("limit") int limit);

    /**
     * 取某赛季净积分最高的前 N 名，供赛季结束归档使用。
     */
    @Select("SELECT user_id AS userId, points AS total "
            + "FROM user_season_points "
            + "WHERE season_id = #{seasonId} AND points <> 0 "
            + "ORDER BY points DESC, user_id ASC "
            + "LIMIT #{limit}")
    List<UserPointsSumVO> topUsersBySeason(@Param("seasonId") Integer seasonId,
                                           @Param("limit") int limit);

    /**
     * 统计排在指定用户之前的人数（用于降级时在数据量可控范围内计算个人排名）。
     */
    @Select("SELECT COUNT(*) "
            + "FROM user_season_points "
            + "WHERE season_id = #{seasonId} AND points <> 0 "
            + "AND (points > #{points} OR (points = #{points} AND user_id < #{userId}))")
    long countAhead(@Param("seasonId") Integer seasonId,
                    @Param("points") int points,
                    @Param("userId") Long userId);
}
