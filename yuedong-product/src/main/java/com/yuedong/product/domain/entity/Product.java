package com.yuedong.product.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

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
