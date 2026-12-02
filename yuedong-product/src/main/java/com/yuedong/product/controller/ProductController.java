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
 * 前台商品接口。
 *
 * <p>统一返回 R 包装体（code/msg/data）；本类只暴露查询能力，商品的增改与上下架在
 * AdminProductController 中，且只返回上架商品。</p>
 */
@RestController
@RequestMapping("/products")
@RequiredArgsConstructor
public class ProductController {

    private final ProductService productService;

    /**
     * 查询启用中的商品分类，按 sort 升序；分类列表缓存 30 分钟，Redis 异常时回源 MySQL。
     *
     * <p>HTTP：GET /products/categories，公开接口，无需登录。</p>
     *
     * @return 分类列表，无数据时返回空数组
     */
    @GetMapping("/categories")
    public R<List<ProductCategory>> categories() {
        return R.ok(productService.categories());
    }

    /**
     * 分页查询上架商品，支持分类、关键词过滤。
     *
     * <p>HTTP：GET /products/page，公开接口；admin 标记固定传 false，服务端强制只查 status = 1。</p>
     *
     * @return 分页结果，含总条数、总页数与当前页数据
     */
    @GetMapping("/page")
    public R<PageDTO<ProductVO>> page(ProductPageQuery query) {
        return R.ok(productService.pageProducts(query, false));
    }

    /**
     * 查询商品详情。
     *
     * <p>HTTP：GET /products/{id}，公开接口；商品不存在或已下架时抛 PRODUCT_NOT_FOUND，
     * 由全局异常处理器转换为统一错误响应。</p>
     *
     * @param id 商品 id
     * @return 含封面与图文详情的商品详情
     */
    @GetMapping("/{id}")
    public R<ProductDetailVO> detail(@PathVariable("id") Long id) {
        return R.ok(productService.detail(id));
    }
}
