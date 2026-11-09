/*
 * 职责：product_category 表实体，映射运动商品分类及其排序、启停状态。
 * 所属层：entity（数据实体）
 * 被谁调用：ProductCategoryMapper、ProductService（前台分类树、商品列表的分类名回填）
 * 依赖：product_category 表
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 商品分类实体。
 *
 * <p>字段含义：id 分类主键，采用 IdType.INPUT，由初始化 SQL 固定指定而非雪花算法生成；
 * name 分类名；sort 展示排序（升序）；status 状态（0 停用 / 1 启用）；createTime/updateTime 审计时间。</p>
 *
 * <p>关键约束：前台只返回 status = 1 的分类；id 手工维护，新增分类时必须显式赋值。</p>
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
