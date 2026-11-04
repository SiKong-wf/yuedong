package com.yuedong.common.domain;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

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
