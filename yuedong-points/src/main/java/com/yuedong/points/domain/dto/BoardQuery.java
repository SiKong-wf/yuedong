/*
 * 榜单查询参数 DTO。
 * 职责：承载赛季总榜接口的分页与赛季筛选条件。
 * 所属层：dto。
 * 被谁调用：BoardController#total 绑定查询串后传给 BoardService#query。
 * 依赖：公共 PageQuery（提供 pageNo/pageSize 及默认值、上限裁剪）。
 */
package com.yuedong.points.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 赛季榜单查询条件。
 *
 * <p>继承自 {@link PageQuery}：pageNo 默认 1、pageSize 默认 10 且上限 100；{@code seasonId} 为空时取当前赛季。
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class BoardQuery extends PageQuery {
    private Integer seasonId;
}
