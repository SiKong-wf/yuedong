package com.yuedong.product.domain.vo;

import lombok.Data;

import java.util.List;

@Data
public class ProductDetailVO {
    private Long id;
    private Long categoryId;
    private String categoryName;
    private String name;
    private String subtitle;
    private Integer price;
    private Integer stock;
    private Integer sold;
    private String coverUrl;
    private List<String> images;
    private String detail;
    private Integer status;
}
