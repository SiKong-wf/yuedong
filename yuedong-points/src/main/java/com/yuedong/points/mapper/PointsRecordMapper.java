/*
 * 积分流水 Mapper。
 * 职责：提供 sport_points_record 的基础 CRUD，以及榜单重建所需的按赛季聚合查询。
 * 所属层：mapper。
 * 被谁调用：PointsService（继承 ServiceImpl 后经由 baseMapper 使用）、BoardService（榜单重建时聚合赛季总分）。
 * 依赖：MyBatis-Plus BaseMapper、MyBatis @Select。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.PointsRecord;
import com.yuedong.points.domain.vo.UserPointsSumVO;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;

/**
 * 积分流水数据访问接口，由 {@code @MapperScan} 注册为代理 Bean。
 *
 * <p>约束：表上存在唯一索引 {@code uk_user_biz(user_id, biz_key)}，插入重复业务键会抛
 * {@code DuplicateKeyException}，业务层依赖该异常实现幂等兜底，不要在此层吞掉。
 */
public interface PointsRecordMapper extends BaseMapper<PointsRecord> {

    /**
     * 按用户聚合某赛季的净积分，供榜单重建使用。
     *
     * <p>聚合放在数据库侧完成：只返回「每人一行」的汇总结果，避免把赛季全部流水明细读进 JVM。
     * {@code HAVING SUM(points) <> 0} 直接过滤掉正负相抵为 0 的用户，减少无意义的 ZSet 成员。
     *
     * <p>依赖覆盖索引 {@code idx_season_user_points(season_id, user_id, points)}：
     * 分组列与聚合列都在索引内，可以走覆盖扫描（实测 90 万行从 4.5s 降到 0.5s）；
     * 只建 {@code (season_id, user_id)} 时每条索引项都要回表取 points，反而更慢。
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
}
