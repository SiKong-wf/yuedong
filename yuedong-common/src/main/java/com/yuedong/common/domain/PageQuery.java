/*
 * 文件说明：分页查询参数基类 PageQuery。
 * 所属层：yuedong-common 公共查询模型。
 * 被调用方：各服务的分页 Query DTO 继承本类，Controller 接收前端分页参数。
 * 依赖：仅 Lombok @Data。
 */
package com.yuedong.common.domain;

import lombok.Data;

/**
 * 页码从 1 开始；字段允许前端传 {@code null}，取值须经 {@link #pageNo()} 与 {@link #pageSize()}（上限 100，防单次拉取过多数据）兜底。
 */
@Data
public class PageQuery {
    private Integer pageNo = 1;
    private Integer pageSize = 10;

    public int pageNo() {
        return pageNo == null || pageNo < 1 ? 1 : pageNo;
    }

    public int pageSize() {
        if (pageSize == null || pageSize < 1) {
            return 10;
        }
        return Math.min(pageSize, 100);
    }

    public long offset() {
        return (long) (pageNo() - 1) * pageSize();
    }
}
