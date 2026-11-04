package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("sport_points_rule")
public class SportPointsRule {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Integer sportType;
    private Integer unitValue;
    private String unit;
    private Integer pointsPerUnit;
    private Integer singleCap;
    private Integer dailyCap;
    private Integer status;
    private String remark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
