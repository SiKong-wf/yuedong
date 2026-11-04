package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("sport_order_item")
public class SportOrderItem {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private Long orderId;
    private Long productId;
    private String productName;
    private String productCover;
    private Integer price;
    private Integer quantity;
    private Integer discountAmount;
    private Integer realAmount;
    private LocalDateTime createTime;
}
