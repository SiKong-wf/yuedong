package com.yuedong.points.domain.vo;

import com.fasterxml.jackson.annotation.JsonFormat;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

@Data
public class PointsRecordVO {
    private Long id;
    private Integer pointsType;
    private String pointsTypeName;
    private Integer points;
    private LocalDate bizDate;
    private String remark;
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime createTime;
}
