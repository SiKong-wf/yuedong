/*
 * 赛季榜单归档实体。
 * 职责：映射 sport_board 表，保存赛季结束时的前 N 名快照。
 * 所属层：entity。
 * 被谁调用：BoardArchiveService（写入与查询）、SportBoardMapper。
 * 依赖：MySQL 表 sport_board（uk_season_user 唯一索引）。
 */
package com.yuedong.points.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

/**
 * 赛季榜单归档行。
 *
 * <p>字段说明：seasonId 赛季 id；userId 用户 id；points 归档时的赛季总积分；
 * rankNo 归档时的名次（1 开始，按积分倒序、同分按 userId 升序）。
 *
 * <p>只归档前 {@code N} 名（当前 100），不存全量：全量可由流水重算，
 * 而归档的价值是「快 + 防 Redis 丢失」，正好覆盖用户真正会看的那一段。
 */
@Data
@TableName("sport_board")
public class SportBoard {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Integer seasonId;
    private Long userId;
    private Integer points;
    private Integer rankNo;
}
