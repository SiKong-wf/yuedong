/*
 * 职责：商品列表项及后台编辑回显返回体。
 * 所属层：vo（出参对象）
 * 被谁调用：ProductController（/products/page）、AdminProductController（/admin/products/page、/admin/products/{id}）
 * 依赖：由 ProductService / ProductListCacheService 从 Product 实体转换
 */

package com.yuedong.product.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/**
 * price 单位为分；status：0 下架 / 1 上架；
 * detail 仅后台编辑回显（editForm）填充，列表查询刻意留空以避免返回大字段。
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
