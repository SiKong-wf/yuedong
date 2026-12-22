/*
 * 职责：商品新增/编辑入参，携带商品基础信息与图文详情。
 * 所属层：dto（入参对象）
 * 被谁调用：AdminProductController（POST /admin/products、PUT /admin/products/{id}）
 * 依赖：jakarta.validation 校验注解；由 ProductService 转为 Product 实体
 */

package com.yuedong.product.domain.dto;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

/**
 * price 单位为分；stock 仅新增时生效（编辑需走独立增量调库存接口）；status：0 下架 / 1 上架，默认 1。
 */
@Data
public class ProductFormDTO {
    @NotNull(message = "分类不能为空")
    private Long categoryId;
    @NotBlank(message = "商品名称不能为空")
    private String name;
    @NotNull(message = "价格不能为空")
    @Min(value = 0, message = "价格不能小于0")
    private Integer price;
    @Min(value = 0, message = "库存不能小于0")
    private Integer stock;
    private String coverUrl;
    private String detail;
    private Integer status = 1;
}
