/*
 * 签到记录实体。
 * 职责：映射 sport_sign_record 表，只记录「谁在哪天签了到」，作为 Redis BitMap 丢失后的重建来源。
 * 所属层：entity。
 * 被谁调用：SignService（签到落库）、SignReconcileService（对账）、SignRecordMapper。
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
 * 签到记录（审计）。
 *
 * <p>字段说明：id 主键；userId 用户 id；signDate 签到日期；createTime 由数据库默认值生成。
 *
 * <p>约束：{@code (user_id, sign_date)} 唯一，既防重复落库，也是 Redis 位图丢失后的重建依据。
 *
 * <p>为什么只存日期：连续签到天数可由日期的连续序列重算，本次积分以
 * {@code sport_points_record} 的签到流水（bizKey {@code sign:{date}}）为唯一事实。
 * 两者都是派生数据，再存一份会让同一事实出现两个真相，一旦不一致反而无法裁决。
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
