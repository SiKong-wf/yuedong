/*
 * 积分流水 Mapper。
 * 职责：提供 sport_points_record 的基础 CRUD 与条件查询能力，无自定义 SQL。
 * 所属层：mapper。
 * 被谁调用：PointsService（继承 ServiceImpl 后经由 baseMapper 使用）、BoardService（榜单重建时全量查询流水）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.PointsRecord;

/**
 * 积分流水数据访问接口，由 {@code @MapperScan} 注册为代理 Bean。
 *
 * <p>约束：表上存在唯一索引 {@code uk_user_biz(user_id, biz_key)}，插入重复业务键会抛
 * {@code DuplicateKeyException}，业务层依赖该异常实现幂等兜底，不要在此层吞掉。
 */
public interface PointsRecordMapper extends BaseMapper<PointsRecord> {
}
