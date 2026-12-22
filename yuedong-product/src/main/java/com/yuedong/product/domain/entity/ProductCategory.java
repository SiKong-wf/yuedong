/*
 * 职责：product_category 表实体，映射运动商品分类及其排序、启停状态。
 * 所属层：entity（数据实体）
 * 被谁调用：ProductCategoryMapper、ProductService、ProductCacheService、ProductListCacheService
 * 依赖：product_category 表
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * id 采用 IdType.INPUT 手工维护（由初始化 SQL 指定，新增需显式赋值）；
 * status：0 停用 / 1 启用，前台仅返回 status = 1 的分类。
 */
@Data
@TableName("product_category")
public class ProductCategory {
    @TableId(type = IdType.INPUT)
    private Long id;
    private String name;
    private Integer sort;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
