/*
 * 职责：商品新增/编辑入参，携带商品基础信息与轮播图数组。
 * 所属层：dto（入参对象）
 * 被谁调用：AdminProductController（POST /admin/products、PUT /admin/products/{id}）
 * 依赖：jakarta.validation 校验注解；由 ProductService 转为 Product 实体
 */

package com.yuedong.product.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.util.List;

/**
 * 商品表单入参。
 *
 * <p>字段含义：categoryId 分类；name 名称；subtitle 副标题；price 单价（分）；stock 库存；
 * coverUrl 封面；images 轮播图地址数组（落库时序列化为 imagesJson）；detail 详情；
 * status 上架状态，默认 1。</p>
 *
 * <p>关键约束：categoryId、name、price、stock 必填；表单不含销量字段，新增时由 Service 强制置 0，
 * 销量只能随下单、取消流程变更。</p>
 */
@Data
public class ProductFormDTO {
    @NotNull(message = "分类不能为空")
    private Long categoryId;
    @NotBlank(message = "商品名称不能为空")
    private String name;
    private String subtitle;
    @NotNull(message = "价格不能为空")
    private Integer price;
    @NotNull(message = "库存不能为空")
    private Integer stock;
    private String coverUrl;
    private List<String> images;
    private String detail;
    private Integer status = 1;
}
