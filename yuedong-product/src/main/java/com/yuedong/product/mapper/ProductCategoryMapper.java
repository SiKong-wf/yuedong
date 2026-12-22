/*
 * 职责：product_category 表数据访问层，仅使用 BaseMapper 通用 CRUD。
 * 所属层：mapper
 * 被谁调用：ProductService、ProductCacheService、ProductListCacheService
 * 依赖：MyBatis-Plus BaseMapper、product_category 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.ProductCategory;

/** 分类数据由初始化 SQL 维护，本服务只读，无自定义 SQL。 */
public interface ProductCategoryMapper extends BaseMapper<ProductCategory> {
}
