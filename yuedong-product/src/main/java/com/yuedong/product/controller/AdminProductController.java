/*
 * 职责：管理端商品接口，提供商品分页（含下架）、编辑回显、新增、编辑、增量调库存与上下架。
 * 所属层：controller（HTTP 入口）
 * 被谁调用：yuedong-web 管理后台经网关 /api/admin/products/** 调用
 * 依赖：ProductService；鉴权由网关 JwtAuthFilter 完成，/api/admin/** 要求 Bearer token 且 role = ADMIN
 */

package com.yuedong.product.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.ProductFormDTO;
import com.yuedong.product.domain.dto.ProductPageQuery;
import com.yuedong.product.domain.vo.ProductVO;
import com.yuedong.product.service.ProductService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 与前台接口的区别：分页不强制过滤上架状态（status 为空查全部）；
 * 管理端权限完全依赖网关对 /api/admin/** 的角色拦截，服务端口不应直接对外暴露。
 */
@RestController
@RequestMapping("/admin/products")
@RequiredArgsConstructor
public class AdminProductController {

    private final ProductService productService;

    @GetMapping("/{id}")
    public R<ProductVO> editForm(@PathVariable("id") Long id) {
        return R.ok(productService.editForm(id));
    }

    @GetMapping("/page")
    public R<PageDTO<ProductVO>> page(ProductPageQuery query) {
        return R.ok(productService.pageProducts(query, true));
    }

    /** 新增商品（初始销量由服务端置 0）。 */
    @PostMapping
    public R<Void> save(@Valid @RequestBody ProductFormDTO dto) {
        productService.saveProduct(dto);
        return R.ok();
    }

    /** 编辑商品基础信息（不覆盖实时库存与销量）。 */
    @PutMapping("/{id}")
    public R<Void> update(@PathVariable("id") Long id, @Valid @RequestBody ProductFormDTO dto) {
        productService.updateProduct(id, dto);
        return R.ok();
    }

    /** 按增量原子调整商品库存（delta &gt; 0 补货，delta &lt; 0 扣减）。 */
    @PutMapping("/{id}/stock")
    public R<Void> adjustStock(@PathVariable("id") Long id, @RequestParam("delta") Integer delta) {
        productService.adjustStock(id, delta);
        return R.ok();
    }

    /** 修改商品上下架状态（0 下架 / 1 上架）。 */
    @PutMapping("/{id}/status")
    public R<Void> status(@PathVariable("id") Long id, @RequestParam("status") Integer status) {
        productService.changeStatus(id, status);
        return R.ok();
    }
}
