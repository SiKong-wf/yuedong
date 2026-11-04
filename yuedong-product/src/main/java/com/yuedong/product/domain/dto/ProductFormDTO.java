package com.yuedong.product.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.util.List;

@Data
public class ProductFormDTO {
    @NotNull(message = "分类不能为空")
    private Long categoryId;
    @NotBlank(message = "商品名称不能为空")
    private String name;
    private String subtitle;
    @NotNull(message = "价格不能为空")
    private Integer price;
    @NotNull(message = "库存不能为空")
    private Integer stock;
    private String coverUrl;
    private List<String> images;
    private String detail;
    private Integer status = 1;
}
