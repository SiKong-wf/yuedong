/*
 * 职责：product 表实体，映射运动商品的标题、价格、库存、销量、上下架状态与详情。
 * 所属层：entity（数据实体）
 * 被谁调用：ProductMapper、ProductService、ProductCacheService、ProductListCacheService、OrderService、SeckillService
 * 依赖：product 表；价格单位为分
 */

package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * price 单位为分；status：0 下架 / 1 上架（前台查询与下单均仅认 1）。
 *
 * <p>关键约束：stock 与 sold 只能通过 ProductMapper#decrStock / #incrStock / #adjustStock 的原子 SQL 变更，
 * 不可用 updateById 直接覆盖，否则会绕过超卖保护与丢失更新防护。</p>
 */
@Data
@TableName("product")
public class Product {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long categoryId;
    private String name;
    private Integer price;
    private Integer stock;
    private Integer sold;
    private String coverUrl;
    private String detail;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
