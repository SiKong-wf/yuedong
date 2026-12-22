/*
 * 职责：product 表数据访问层，提供库存/销量原子更新、轻量库存快照与布隆预热游标查询 SQL。
 * 所属层：mapper
 * 被谁调用：ProductService、ProductCacheService、ProductListCacheService、ProductBloomFilterService、OrderService、SeckillService
 * 依赖：MyBatis-Plus BaseMapper、product 表
 */

package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.Product;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.Update;

import java.util.List;

/**
 * 库存与销量变更一律使用单条带条件 UPDATE，由数据库行锁保证并发安全，避免超卖与丢失更新。
 */
public interface ProductMapper extends BaseMapper<Product> {

    /**
     * 原子扣减库存并累加销量；WHERE 校验 status = 1 且 stock &gt;= quantity，返回 0 表示库存不足或已下架。
     */
    @Update("UPDATE product SET stock = stock - #{quantity}, sold = sold + #{quantity} " +
            "WHERE id = #{id} AND status = 1 AND stock >= #{quantity}")
    int decrStock(@Param("id") Long id, @Param("quantity") int quantity);

    /**
     * 回补库存并回退销量（GREATEST 防止销量为负）；不校验状态，调用方需保证同一订单仅回补一次。
     */
    @Update("UPDATE product SET stock = stock + #{quantity}, sold = GREATEST(sold - #{quantity}, 0) " +
            "WHERE id = #{id}")
    int incrStock(@Param("id") Long id, @Param("quantity") int quantity);

    /**
     * 管理端按增量原子调整商品库存（正数补货、负数扣减），禁止把库存调成负数，避免全量覆盖造成丢失更新。
     */
    @Update("UPDATE product SET stock = stock + #{delta} WHERE id = #{id} AND stock + #{delta} >= 0")
    int adjustStock(@Param("id") Long id, @Param("delta") int delta);

    /**
     * 轻量查询商品上下架状态、库存与销量，供库存缓存回源使用，避免拉取大文本 detail 字段。
     */
    @Select("SELECT id, status, stock, sold FROM product WHERE id = #{id}")
    Product selectStockSnapshotById(@Param("id") Long id);

    /**
     * 游标分页查询上架商品 ID，供布隆过滤器冷启动预热与每周重建使用。
     */
    @Select("SELECT id FROM product WHERE status = 1 AND id > #{lastId} ORDER BY id ASC LIMIT #{limit}")
    List<Long> selectOnSaleIdsAfter(@Param("lastId") Long lastId, @Param("limit") int limit);
}
