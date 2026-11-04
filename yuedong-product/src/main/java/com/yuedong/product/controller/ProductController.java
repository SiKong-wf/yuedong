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

@RestController
@RequestMapping("/products")
@RequiredArgsConstructor
public class ProductController {

    private final ProductService productService;

    @GetMapping("/categories")
    public R<List<ProductCategory>> categories() {
        return R.ok(productService.categories());
    }

    @GetMapping("/page")
    public R<PageDTO<ProductVO>> page(ProductPageQuery query) {
        return R.ok(productService.pageProducts(query, false));
    }

    @GetMapping("/{id}")
    public R<ProductDetailVO> detail(@PathVariable("id") Long id) {
        return R.ok(productService.detail(id));
    }
}
