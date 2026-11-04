package com.yuedong.points.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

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
