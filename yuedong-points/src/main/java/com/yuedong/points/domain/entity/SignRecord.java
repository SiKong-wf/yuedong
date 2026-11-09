/*
 * 签到记录实体。
 * 职责：映射 sport_sign_record 表，作为 Redis BitMap 的落库审计与连续天数快照。
 * 所属层：entity。
 * 被谁调用：SignService（写入与查询最近一次签到）、SignRecordMapper。
 * 依赖：MySQL 表 sport_sign_record（uk_user_date 唯一索引）。
 */
package com.yuedong.points.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 签到记录。
 *
 * <p>字段说明：id 主键；userId 用户 id；signDate 签到日期；continuousDays 当日连续签到天数快照；
 * points 本次签到合计积分（含奖励）；createTime 由数据库默认值生成。
 * 约束：{@code (user_id, sign_date)} 唯一，是签到防重的数据库兜底；签到事实以 Redis BitMap 为准。
 */
@Data
@TableName("sport_sign_record")
public class SignRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private LocalDate signDate;
    private Integer continuousDays;
    private Integer points;
    private LocalDateTime createTime;
}
