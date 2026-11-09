/*
 * 职责：product_category 表数据访问层，仅使用 BaseMapper 通用 CRUD。
 * 所属层：mapper
 * 被谁调用：ProductService（查询启用中的分类、构造分类名映射）
 * 依赖：MyBatis-Plus BaseMapper、product_category 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.ProductCategory;

/**
 * 商品分类 Mapper。
 *
 * <p>分类数据由运营在初始化 SQL 中维护，本服务只读，因此没有自定义 SQL。</p>
 */
public interface ProductCategoryMapper extends BaseMapper<ProductCategory> {
}
