/*
 * 职责：商品列表项返回体，供前后台商品列表展示。
 * 所属层：vo（出参对象）
 * 被谁调用：ProductController（/products/page）、AdminProductController（/admin/products/page）
 * 依赖：由 ProductService#toVO 从 Product 实体转换，并补充分类名
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/**
 * 商品列表项。
 *
 * <p>字段含义：id、categoryId/categoryName 分类 id 与名称、name、price 单价（分）、
 * stock 库存、sold 已售、coverUrl 封面、status 上下架状态。</p>
 *
 * <p>列表项不含详情正文，避免列表接口返回大字段。</p>
 */
@Data
public class ProductVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    private Long categoryId;
    private String categoryName;
    private String name;
    private Integer price;
    private Integer stock;
    private Integer sold;
    private String coverUrl;
    private Integer status;
    private String detail;
}
