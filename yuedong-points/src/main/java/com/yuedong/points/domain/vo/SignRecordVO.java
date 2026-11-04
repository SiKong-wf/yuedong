package com.yuedong.points.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class SignRecordVO {
    private String month;
    private List<Integer> signedDays;
    private Integer continuousDays;
}
