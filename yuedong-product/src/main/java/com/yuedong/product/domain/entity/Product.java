/*
 * 职责：product 表实体，映射运动商品的标题、价格、库存、销量、上下架状态与详情。
 * 所属层：entity（数据实体）
 * 被谁调用：ProductMapper、ProductService（增改查）、OrderService（下单校验状态并读取价格）
 * 依赖：product 表；价格、库存均为整型，价格单位为分
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 商品实体。
 *
 * <p>字段含义：id 雪花主键；categoryId 所属分类；name 商品名称；subtitle 副标题；
 * price 单价（分）；stock 剩余库存；sold 已售数量；coverUrl 封面图；
 * imagesJson 轮播图 JSON 数组字符串，由 Service 解析为 List；detail 图文详情；
 * status 上架状态（0 下架 / 1 上架），前台查询与下单都只认 1。</p>
 *
 * <p>关键约束：stock 与 sold 只能通过 ProductMapper#decrStock / #incrStock 的原子 SQL 变更，
 * 不要用 updateById 直接覆盖，否则会绕过超卖保护。</p>
 */
@Data
@TableName("product")
public class Product {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long categoryId;
    private String name;
    private String subtitle;
    private Integer price;
    private Integer stock;
    private Integer sold;
    private String coverUrl;
    private String imagesJson;
    private String detail;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
