package com.yuedong.product.domain.vo;

import lombok.Data;

@Data
public class OrderItemVO {
    private Long productId;
    private String productName;
    private String productCover;
    private Integer price;
    private Integer quantity;
    private Integer discountAmount;
    private Integer realAmount;
}
