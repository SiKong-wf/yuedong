/*
 * 签到记录实体。
 * 职责：映射 sport_sign_record 表，只记录「谁在哪天签了到」，作为 Redis BitMap 丢失后的重建来源。
 * 所属层：entity。
 * 被谁调用：SignService（签到落库）、SignReconcileService（对账）、SignRecordCleanupService（按月清理）、SignRecordMapper。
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
 * 约束：{@code (user_id, sign_date)} 唯一，既是防重主键约束，也是 Redis 位图丢失后的重建依据。
 *
 * <p>只存日期而不存连续天数和积分：连续天数可由日期序列重算，积分以
 * {@code sport_points_record} 的签到流水（{@code sign:{date}}）为唯一事实，避免派生数据双写漂移。
 */
@Data
@TableName("sport_sign_record")
public class SignRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private LocalDate signDate;
    private LocalDateTime createTime;
}
