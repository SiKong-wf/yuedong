/*
 * 积分流水 Mapper。
 * 职责：提供 sport_points_record 的基础 CRUD，以及榜单重建所需的按赛季聚合查询。
 * 所属层：mapper。
 * 被谁调用：PointsService（继承 ServiceImpl 后经由 baseMapper 使用）、BoardService（榜单重建时聚合赛季总分）。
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
 * 积分流水数据访问接口，由 {@code @MapperScan} 注册为代理 Bean。
 *
 * <p>约束：表上存在唯一索引 {@code uk_user_biz(user_id, biz_key)}，插入重复业务键会抛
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
     * 按用户聚合某赛季的净积分。榜单重建/降级已改读 user_season_points，此查询仅供升级回填与人工对账。
     *
     * <p>聚合放在数据库侧完成：只返回「每人一行」的汇总结果，避免把赛季全部流水明细读进 JVM。
     * {@code HAVING SUM(points) <> 0} 直接过滤掉正负相抵为 0 的用户，减少无意义的 ZSet 成员。
     *
     * <p>原覆盖索引 {@code idx_season_user_points} 已移除（写路径已改为同事务维护 {@code user_season_points}），
     * 执行此对账查询时可能走 {@code idx_season_type} 或全表扫描，建议仅在低峰期人工执行。
     *
     * @param seasonId 赛季 id
     * @return 每位用户的净积分，净积分为 0 的用户不出现在结果中
     */
    @Select("SELECT user_id AS userId, SUM(points) AS total "
            + "FROM sport_points_record "
            + "WHERE season_id = #{seasonId} "
            + "GROUP BY user_id "
            + "HAVING SUM(points) <> 0")
    List<UserPointsSumVO> sumPointsBySeason(@Param("seasonId") Integer seasonId);

    /**
     * 按积分类型聚合某用户某一天的积分，供「今日积分」汇总使用。
     *
     * <p>聚合下推到 SQL：只返回「每种类型一行」（最多 3 行），不再把当天流水整行读进 JVM。
     * 依赖覆盖索引 {@code idx_user_date_type_points(user_id, biz_date, points_type, points)}，
     * 分组列与聚合列都在索引内，无需回表。
     *
     * @param userId  用户 id
     * @param bizDate 业务日期
     * @return 每种积分类型的当日净积分；当天无流水时返回空列表
     */
    @Select("SELECT points_type AS pointsType, SUM(points) AS total "
            + "FROM sport_points_record "
            + "WHERE user_id = #{userId} AND biz_date = #{bizDate} "
            + "GROUP BY points_type")
    List<PointsTypeSumVO> sumPointsByType(@Param("userId") Long userId,
                                          @Param("bizDate") LocalDate bizDate);
}
