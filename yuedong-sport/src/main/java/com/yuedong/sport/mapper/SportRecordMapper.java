/*
 * 文件说明：运动记录 Mapper（mapper 层）。
 * 职责：提供 sport_record 的基础 CRUD，以及 sport_submission 幂等台账的加锁查询与写入。
 * 被谁调用：SportService（继承 ServiceImpl 后通过 baseMapper 调用）。
 * 依赖：MyBatis-Plus BaseMapper、sport_record 表、sport_submission 表。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.SportRecord;

/**
 * 幂等台账 sport_submission 以 (user_id, request_id) 为主键，记录删除后仍可防止网络重试复活。
 */
public interface SportRecordMapper extends BaseMapper<SportRecord> {
    @org.apache.ibatis.annotations.Select("SELECT record_id AS id, user_sport_id, duration_sec FROM sport_submission "
            + "WHERE user_id=#{userId} AND request_id=#{requestId} FOR UPDATE")
    SportRecord findSubmission(@org.apache.ibatis.annotations.Param("userId") Long userId,
                               @org.apache.ibatis.annotations.Param("requestId") String requestId);

    @org.apache.ibatis.annotations.Insert("INSERT INTO sport_submission(user_id,request_id,record_id,user_sport_id,duration_sec) "
            + "VALUES(#{row.userId},#{requestId},#{row.id},#{row.userSportId},#{row.durationSec})")
    void remember(@org.apache.ibatis.annotations.Param("row") SportRecord row,
                  @org.apache.ibatis.annotations.Param("requestId") String requestId);
}
