package com.yuedong.product.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.product.domain.entity.Coupon;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

public interface CouponMapper extends BaseMapper<Coupon> {

    @Update("UPDATE coupon SET issue_num = issue_num + 1 " +
            "WHERE id = #{id} AND status = 3 AND issue_num < total_num")
    int incrIssueNum(@Param("id") Long id);

    @Update("UPDATE coupon SET used_num = used_num + #{amount} WHERE id = #{id}")
    int incrUsedNum(@Param("id") Long id, @Param("amount") int amount);

    @Update("UPDATE coupon SET used_num = used_num - #{amount} WHERE id = #{id} AND used_num >= #{amount}")
    int decrUsedNum(@Param("id") Long id, @Param("amount") int amount);
}
