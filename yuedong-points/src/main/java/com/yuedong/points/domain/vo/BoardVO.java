package com.yuedong.points.domain.vo;

import lombok.Data;

import java.util.List;

@Data
public class BoardVO {
    private Integer seasonId;
    private String seasonName;
    private Integer myRank;
    private Integer myPoints;
    private Long total;
    private Long pages;
    private List<BoardItemVO> list;
}
