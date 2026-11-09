/*
 * 积分流水实体。
 * 职责：映射 sport_points_record 表，是本服务唯一的「积分账本」，所有积分增减都以追加流水的方式记录。
 * 所属层：entity。
 * 被谁调用：PointsService、BoardService（榜单重建聚合）、PointsRecordMapper。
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
 * <p>字段说明：
 * <ul>
 *   <li>id 主键，自增；userId 用户 id；sportRecordId 运动记录 id（签到等为 null）；</li>
 *   <li>sportType 运动类型 id，签到固定为 0；bizKey 业务幂等键（sport:{id}、sign:{date}、adjust:{id}）；</li>
 *   <li>pointsType 积分类型：1 运动、2 签到、3 连续签到奖励、4 调整；</li>
 *   <li>points 积分数量，负数为扣回；seasonId 所属赛季；</li>
 *   <li>bizDate 业务日期（用于按日汇总与日上限），与 createTime 可能不同（如延迟消息、扣回沿用原日期）；</li>
 *   <li>remark 展示用备注；createTime 由数据库默认值生成。</li>
 * </ul>
 * 约束：{@code (user_id, biz_key)} 唯一，任何写入方都必须容忍重复插入异常。
 */
@Data
@TableName("sport_points_record")
public class PointsRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private Long sportRecordId;
    private Integer sportType;
    private String bizKey;
    private Integer pointsType;
    private Integer points;
    private Integer seasonId;
    private LocalDate bizDate;
    private String remark;
    private LocalDateTime createTime;
}
