package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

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
