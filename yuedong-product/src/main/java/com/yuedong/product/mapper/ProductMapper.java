/*
 * 职责：product 表数据访问层，在 BaseMapper 之外提供库存扣减与回补的原子 SQL。
 * 所属层：mapper
 * 被谁调用：ProductService（商品增改查）、OrderService（下单扣库存、取消/超时回补库存）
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
 * 商品 Mapper。
 *
 * <p>库存与销量变更一律使用单条带条件的 UPDATE，由数据库行锁保证并发安全，
 * 不做“先查询再更新”，以避免超卖与丢失更新。</p>
 */
public interface ProductMapper extends BaseMapper<Product> {

    /**
     * 扣减库存并累加销量（下单时调用）。
     *
     * <p>WHERE 同时校验 status = 1 与 stock >= quantity，返回 0 表示库存不足或商品已下架，
     * 调用方据此抛业务异常。SQL 里的条件即乐观校验，不需要额外加锁。</p>
     *
     * @return 影响行数，1 成功，0 失败
     */
    @Update("UPDATE product SET stock = stock - #{quantity}, sold = sold + #{quantity} " +
            "WHERE id = #{id} AND status = 1 AND stock >= #{quantity}")
    int decrStock(@Param("id") Long id, @Param("quantity") int quantity);

    /**
     * 回补库存并回退销量（取消订单、超时关单时调用）。
     *
     * <p>GREATEST(sold - quantity, 0) 兜底防止销量被减成负数；由于不校验状态，
     * 调用方必须保证同一订单只回补一次（见 OrderService#cancelInternal 的状态条件更新）。</p>
     *
     * @return 影响行数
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
