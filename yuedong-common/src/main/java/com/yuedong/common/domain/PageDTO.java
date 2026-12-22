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
 * 空结果请使用 {@link #empty()}，避免返回 {@code null} 增加前端判空负担。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class PageDTO<T> {
    private Long total;
    private Long pages;
    private List<T> list;

    public static <T> PageDTO<T> of(Long total, Long pages, List<T> list) {
        return new PageDTO<>(total, pages, list);
    }

    public static <T> PageDTO<T> empty() {
        return new PageDTO<>(0L, 0L, List.of());
    }
}
