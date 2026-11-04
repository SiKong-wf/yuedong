package com.yuedong.sport.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDateTime;

@Data
public class SportRecordVO {
    private Long id;
    private Long userId;
    private Integer sportType;
    private String sportTypeName;
    private Integer distance;
    private Integer duration;
    private Integer calories;
    private Integer points;
    private String clientRecordNo;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime startTime;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime endTime;
    private Integer status;
    private String remark;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
}
