/*
 * 文件说明：分页查询参数基类 PageQuery。
 * 所属层：yuedong-common 公共查询模型。
 * 被调用方：各服务的分页 Query DTO 继承本类，Controller 接收前端分页参数。
 * 依赖：仅 Lombok @Data。
 */
package com.yuedong.common.domain;

import lombok.Data;

/**
 * 分页查询参数基类。
 *
 * <p>pageNo 从 1 开始，默认 1；pageSize 默认 10、最大 100。
 * 字段允许前端传 null，实际取值请调用 {@link #pageNo()}、{@link #pageSize()} 做兜底。</p>
 */
@Data
public class PageQuery {
    private Integer pageNo = 1;
    private Integer pageSize = 10;

    /**
     * 返回合法页码：null 或小于 1 时按 1 处理。
     */
    public int pageNo() {
        return pageNo == null || pageNo < 1 ? 1 : pageNo;
    }

    /**
     * 返回合法页大小：null 或小于 1 时按 10 处理，超过 100 时截断为 100，防止一次拉取过多数据。
     */
    public int pageSize() {
        if (pageSize == null || pageSize < 1) {
            return 10;
        }
        return Math.min(pageSize, 100);
    }

    /**
     * 计算 SQL 偏移量，供 MyBatis-Plus 分页查询使用。
     */
    public long offset() {
        return (long) (pageNo() - 1) * pageSize();
    }
}
