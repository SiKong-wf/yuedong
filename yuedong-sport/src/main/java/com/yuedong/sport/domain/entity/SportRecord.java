/**
 * 文件说明：运动记录实体（entity 层，对应 sport_record 表）。
 * 职责：承载用户提交的运动数据、计算出的原始积分与审核状态。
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
 * 字段说明：id 雪花主键；userId 所属用户；sportType 运动类型；distanceM 距离（米）；
 * durationSec 时长（秒）；calories 卡路里；rawPoints 按规则计算的原始积分；
 * startTime/endTime 运动起止时间；source 来源（1 手动、2 设备、3 第三方）；
 * clientRecordNo 客户端幂等号，与 userId 组成唯一索引 uk_user_client；
 * status 状态（0 待计算、1 已计分、2 审核中、3 已失效）；deviceId 设备标识；
 * remark 备注/申诉原因；createTime/updateTime 由数据库维护。
 */
@Data
@TableName("sport_record")
public class SportRecord {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long userId;
    private Integer sportType;
    private Integer distanceM;
    private Integer durationSec;
    private Integer calories;
    private Integer rawPoints;
    private LocalDateTime startTime;
    private LocalDateTime endTime;
    private Integer source;
    private String clientRecordNo;
    private Integer status;
    private String deviceId;
    private String remark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
