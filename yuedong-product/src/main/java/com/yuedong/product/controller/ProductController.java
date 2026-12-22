/*
 * 职责：前台商品只读接口，提供分类列表、商品分页与商品详情。
 * 所属层：controller（HTTP 入口）
 * 被谁调用：yuedong-web 前台页面经网关 /api/products/** 调用（StripPrefix 后落到 /products/**）
 * 依赖：ProductService；鉴权由网关 JwtAuthFilter 完成，GET /api/products/** 属于公开路径，无需登录
 */

package com.yuedong.product.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.ProductPageQuery;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductDetailVO;
import com.yuedong.product.domain.vo.ProductVO;
import com.yuedong.product.service.ProductService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 仅暴露公开只读查询且强制只返回上架商品（status = 1）；商品管理接口见 AdminProductController。
 */
@RestController
@RequestMapping("/products")
@RequiredArgsConstructor
public class ProductController {

    private final ProductService productService;

    /** 查询启用中的商品分类（按 sort 升序，缓存 30 分钟，Redis 异常时回源 MySQL）。 */
    @GetMapping("/categories")
    public R<List<ProductCategory>> categories() {
        return R.ok(productService.categories());
    }

    @GetMapping("/page")
    public R<PageDTO<ProductVO>> page(ProductPageQuery query) {
        return R.ok(productService.pageProducts(query, false));
    }

    /** 查询上架商品详情；不存在或已下架时抛 PRODUCT_NOT_FOUND。 */
    @GetMapping("/{id}")
    public R<ProductDetailVO> detail(@PathVariable("id") Long id) {
        return R.ok(productService.detail(id));
    }
}
