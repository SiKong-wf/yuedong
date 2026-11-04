package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("coupon")
public class Coupon {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private String name;
    private Integer discountType;
    private Integer discountValue;
    private Integer thresholdAmount;
    private Integer maxDiscountAmount;
    private Integer totalNum;
    private Integer issueNum;
    private Integer usedNum;
    private Integer userLimit;
    private LocalDateTime issueBeginTime;
    private LocalDateTime issueEndTime;
    private Integer termDays;
    private LocalDateTime termBeginTime;
    private LocalDateTime termEndTime;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
