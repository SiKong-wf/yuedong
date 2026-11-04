package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.Product;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

public interface ProductMapper extends BaseMapper<Product> {

    @Update("UPDATE product SET stock = stock - #{quantity}, sold = sold + #{quantity} " +
            "WHERE id = #{id} AND status = 1 AND stock >= #{quantity}")
    int decrStock(@Param("id") Long id, @Param("quantity") int quantity);
}
