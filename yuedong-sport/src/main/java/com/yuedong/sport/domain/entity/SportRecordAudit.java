/**
 * 文件说明：运动记录审核流水实体（entity 层，对应 sport_record_audit 表）。
 * 职责：记录每次审核的动作与前后状态，只追加不修改，便于追溯。
 * 被谁调用：SportRecordAuditMapper、SportService.audit。
 * 依赖：无。
 */
package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动记录审核流水实体。
 * 字段说明：id 自增主键；recordId 被审核记录；adminId 管理员 id；
 * action 动作（1 通过、2 判定无效）；beforeStatus/afterStatus 审核前后状态；reason 审核原因；
 * createTime 由数据库默认值维护。
 */
@Data
@TableName("sport_record_audit")
public class SportRecordAudit {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long recordId;
    private Long adminId;
    private Integer action;
    private Integer beforeStatus;
    private Integer afterStatus;
    private String reason;
    private LocalDateTime createTime;
}
