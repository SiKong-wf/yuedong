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

/** {@code myRank} 为 0 表示未登录或未上榜；{@code list/total/pages} 仅 {@code /total} 分页接口填充。 */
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
