/*
 * 文件说明：分页结果包装 PageDTO<T>。
 * 所属层：yuedong-common 公共返回体。
 * 被调用方：各服务分页查询接口，把 MyBatis-Plus 分页结果转换为对外的 total/pages/list。
 * 依赖：Java 集合与 Lombok，无业务依赖。
 */
package com.yuedong.common.domain;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

/**
 * 分页结果包装。
 *
 * <p>字段统一在此说明：total 为总记录数，pages 为总页数，list 为当前页数据。
 * 空结果使用 {@link #empty()}，避免返回 null 导致前端判空。</p>
 *
 * @param <T> 列表元素类型
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class PageDTO<T> {
    private Long total;
    private Long pages;
    private List<T> list;

    /**
     * 构造分页结果。
     *
     * @param total 总记录数
     * @param pages 总页数
     * @param list  当前页数据
     */
    public static <T> PageDTO<T> of(Long total, Long pages, List<T> list) {
        return new PageDTO<>(total, pages, list);
    }

    /**
     * 构造空分页结果（total=0、pages=0、list 为空集合）。
     */
    public static <T> PageDTO<T> empty() {
        return new PageDTO<>(0L, 0L, List.of());
    }
}
