package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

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
