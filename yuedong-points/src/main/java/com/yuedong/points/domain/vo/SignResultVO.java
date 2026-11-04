package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class SignResultVO {
    private Integer signDays;
    private Integer signPoints;
    private Integer rewardPoints;
    private Integer totalPoints;
}
