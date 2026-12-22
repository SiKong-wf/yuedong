/*
 * 职责：商品列表查询参数，承载分页页码、分类、关键词与状态筛选条件。
 * 所属层：dto（入参对象）
 * 被谁调用：ProductController（前台 /products/page）、AdminProductController（后台 /admin/products/page）
 * 依赖：yuedong-common 的 PageQuery（pageNo、pageSize）
 */

package com.yuedong.product.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

/** status 仅后台查询生效，前台查询由 Service 强制限定为 1（上架）。 */
@Data
@EqualsAndHashCode(callSuper = true)
public class ProductPageQuery extends PageQuery {
    private Long categoryId;
    private String keyword;
    private Integer status;
}
