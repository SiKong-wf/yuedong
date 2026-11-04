package com.yuedong.product.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Data
@EqualsAndHashCode(callSuper = true)
public class ProductPageQuery extends PageQuery {
    private Long categoryId;
    private String keyword;
    private Integer status;
}
