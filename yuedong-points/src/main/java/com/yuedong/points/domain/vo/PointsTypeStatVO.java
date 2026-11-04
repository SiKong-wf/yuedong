package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class PointsTypeStatVO {
    private Integer type;
    private String typeName;
    private Integer points;
    private Integer maxPoints;
}
