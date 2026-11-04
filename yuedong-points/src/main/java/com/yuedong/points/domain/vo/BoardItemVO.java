package com.yuedong.points.domain.vo;

import lombok.Data;

@Data
public class BoardItemVO {
    private Integer rank;
    private Long userId;
    private String nickname;
    private String avatar;
    private Integer points;
}
