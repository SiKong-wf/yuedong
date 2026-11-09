/*
 * 榜单返回 VO。
 * 职责：封装赛季信息、分页榜单列表以及当前用户的排名摘要。
 * 所属层：vo。
 * 被谁调用：BoardService（query/myRank/emptyBoard 组装），经 BoardController 返回。
 * 依赖：BoardItemVO。
 */
package com.yuedong.points.domain.vo;

import lombok.Data;

import java.util.List;

/**
 * 赛季榜单返回体。
 *
 * <p>字段说明：seasonId/seasonName 赛季信息；myRank 我的名次（0 表示未登录或未上榜）；
 * myPoints 我的赛季积分；total 上榜人数；pages 总页数；list 当前页榜单行（仅 /total 接口填充）。
 */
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
