/**
 * 文件说明：运动记录实体（entity 层，对应 sport_record 表）。
 * 职责：只记录谁、做了什么运动、运动了多久、何时提交。
 * 被谁调用：SportRecordMapper、SportService。
 * 依赖：无。
 */
package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动记录实体。
 * 字段说明：id 雪花主键；userId 所属用户；userSportId 用户自建运动 id；
 * durationSec 时长（秒）；createTime 提交时间（由数据库默认值生成）。
 */
@Data
@TableName("sport_record")
public class SportRecord {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long userId;
    private Long userSportId;
    private Integer durationSec;
    private LocalDateTime createTime;
}
