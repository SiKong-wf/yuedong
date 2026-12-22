/*
 * 职责：商品详情返回体，在列表字段基础上补充图文详情。
 * 所属层：vo（出参对象）
 * 被谁调用：ProductController（GET /products/{id}）
 * 依赖：由 ProductService#detail 从 Product 实体转换
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/**
 * price 单位为分；仅上架商品（status = 1）可返回本对象，下架或不存在时抛 PRODUCT_NOT_FOUND。
 */
@Data
public class ProductDetailVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    private Long categoryId;
    private String categoryName;
    private String name;
    private Integer price;
    private Integer stock;
    private Integer sold;
    private String coverUrl;
    private String detail;
    private Integer status;
}
