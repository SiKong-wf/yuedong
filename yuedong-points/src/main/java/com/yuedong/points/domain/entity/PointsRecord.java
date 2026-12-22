/*
 * 积分流水实体。
 * 职责：映射 sport_points_record 表，是本服务唯一的「积分账本」，所有积分增减都以追加流水的方式记录。
 * 所属层：entity。
 * 被谁调用：PointsService、PointsRecordMapper。
 * 依赖：MySQL 表 sport_points_record（含唯一索引 uk_user_biz、按日/赛季查询索引）。
 */
package com.yuedong.points.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 积分流水（只增不改不删）。
 *
 * <ul>
 *   <li>{@code bizKey}：业务幂等键（{@code sport:{id}} / {@code sign:{date}} / {@code adjust:{id}}），
 *       {@code (user_id, biz_key)} 唯一，写入方需容忍重复插入异常；</li>
 *   <li>{@code pointsType}：1 运动、2 签到、3 连续签到奖励、4 调整；{@code points} 为负表示扣回；</li>
 *   <li>{@code sportRecordId} / {@code userSportId} 在签到流水为空；{@code bizDate} 用于按日汇总与日上限。</li>
 * </ul>
 */
@Data
@TableName("sport_points_record")
public class PointsRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private Long sportRecordId;
    private Long userSportId;
    private String bizKey;
    private Integer pointsType;
    private Integer points;
    private Integer seasonId;
    private LocalDate bizDate;
    private LocalDateTime createTime;
}
