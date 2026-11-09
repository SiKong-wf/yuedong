/*
 * 职责：商品详情返回体，在列表字段基础上补充轮播图数组与图文详情。
 * 所属层：vo（出参对象）
 * 被谁调用：ProductController（GET /products/{id}）
 * 依赖：由 ProductService#detail 从 Product 实体转换，imagesJson 会被解析为 images 数组
 */

package com.yuedong.product.domain.vo;

import lombok.Data;

import java.util.List;

/**
 * 商品详情。
 *
 * <p>字段含义：在商品列表字段基础上增加 images 轮播图地址数组与 detail 图文详情。</p>
 *
 * <p>关键约束：只有上架（status = 1）的商品才会返回本对象，下架或不存在时抛 PRODUCT_NOT_FOUND。</p>
 */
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
