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
 * 商品详情。
 *
 * <p>字段含义：在商品列表字段基础上增加 detail 图文详情。</p>
 *
 * <p>关键约束：只有上架（status = 1）的商品才会返回本对象，下架或不存在时抛 PRODUCT_NOT_FOUND。</p>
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
