/*
 * 职责：管理端商品接口，提供商品分页（含下架）、新增、编辑与上下架。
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
 * 管理端商品接口。
 *
 * <p>与前台接口的差别：分页不强制过滤上架状态，可按 status 查全部商品；
 * 写操作的入参通过 @Valid 触发校验，失败时由全局异常处理器返回参数错误。</p>
 *
 * <p>关键约束：本类没有独立的权限校验代码，管理端权限完全依赖网关对 /api/admin/** 的角色拦截，
 * 服务端口不应直接对外暴露。</p>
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

    /**
     * 分页查询全部商品（含下架）。
     *
     * <p>HTTP：GET /admin/products/page，需管理员 token；admin 标记传 true，
     * 此时 status 参数生效，为空则不过滤状态。</p>
     */
    @GetMapping("/page")
    public R<PageDTO<ProductVO>> page(ProductPageQuery query) {
        return R.ok(productService.pageProducts(query, true));
    }

    /**
     * 新增商品。
     *
     * <p>HTTP：POST /admin/products，需管理员 token；销量由服务端置 0。</p>
     *
     * @return 成功时 data 为空
     */
    @PostMapping
    public R<Void> save(@Valid @RequestBody ProductFormDTO dto) {
        productService.saveProduct(dto);
        return R.ok();
    }

    /**
     * 编辑商品基础信息（不覆盖实时库存与销量）。
     *
     * <p>HTTP：PUT /admin/products/{id}，需管理员 token；商品不存在时抛 PRODUCT_NOT_FOUND。</p>
     */
    @PutMapping("/{id}")
    public R<Void> update(@PathVariable("id") Long id, @Valid @RequestBody ProductFormDTO dto) {
        productService.updateProduct(id, dto);
        return R.ok();
    }

    /**
     * 按增量原子调整商品库存（delta > 0 补货，delta < 0 扣减）。
     *
     * <p>HTTP：PUT /admin/products/{id}/stock?delta=10，需管理员 token。</p>
     */
    @PutMapping("/{id}/stock")
    public R<Void> adjustStock(@PathVariable("id") Long id, @RequestParam("delta") Integer delta) {
        productService.adjustStock(id, delta);
        return R.ok();
    }

    /**
     * 修改商品上下架状态。
     *
     * <p>HTTP：PUT /admin/products/{id}/status?status=0|1，需管理员 token；status 由查询参数传入。</p>
     */
    @PutMapping("/{id}/status")
    public R<Void> status(@PathVariable("id") Long id, @RequestParam("status") Integer status) {
        productService.changeStatus(id, status);
        return R.ok();
    }
}
