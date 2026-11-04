package com.yuedong.common.domain;

import lombok.Data;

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
