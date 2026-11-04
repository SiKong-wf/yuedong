package com.yuedong.product.domain.vo;

import lombok.Data;

@Data
public class ProductVO {
    private Long id;
    private Long categoryId;
    private String categoryName;
    private String name;
    private String subtitle;
    private Integer price;
    private Integer stock;
    private Integer sold;
    private String coverUrl;
    private Integer status;
}
