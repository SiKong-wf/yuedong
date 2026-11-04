package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("user_coupon")
public class UserCoupon {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long userId;
    private Long couponId;
    private String requestId;
    private LocalDateTime termBeginTime;
    private LocalDateTime termEndTime;
    private LocalDateTime usedTime;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
