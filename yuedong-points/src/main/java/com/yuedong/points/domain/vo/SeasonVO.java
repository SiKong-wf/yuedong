package com.yuedong.points.domain.vo;

import lombok.Data;

import java.time.LocalDate;

@Data
public class SeasonVO {
    private Integer id;
    private String name;
    private LocalDate beginDate;
    private LocalDate endDate;
    private Integer status;
}
