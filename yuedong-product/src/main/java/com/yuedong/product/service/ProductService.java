package com.yuedong.product.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.product.domain.dto.ProductFormDTO;
import com.yuedong.product.domain.dto.ProductPageQuery;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.ProductCategory;
import com.yuedong.product.domain.vo.ProductDetailVO;
import com.yuedong.product.domain.vo.ProductVO;
import com.yuedong.product.mapper.ProductCategoryMapper;
import com.yuedong.product.mapper.ProductMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.BeanUtils;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class ProductService extends ServiceImpl<ProductMapper, Product> {

    private final ProductCategoryMapper categoryMapper;
    private final ObjectMapper objectMapper;

    public List<ProductCategory> categories() {
        return categoryMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<ProductCategory>()
                        .eq(ProductCategory::getStatus, 1)
                        .orderByAsc(ProductCategory::getSort));
    }

    public PageDTO<ProductVO> pageProducts(ProductPageQuery query, boolean admin) {
        Page<Product> page = new Page<>(query.pageNo(), query.pageSize());
        lambdaQuery()
                .eq(!admin, Product::getStatus, 1)
                .eq(admin && query.getStatus() != null, Product::getStatus, query.getStatus())
                .eq(query.getCategoryId() != null, Product::getCategoryId, query.getCategoryId())
                .like(StringUtils.hasText(query.getKeyword()), Product::getName, query.getKeyword())
                .orderByDesc(Product::getCreateTime)
                .page(page);
        Map<Long, String> categoryNames = categoryNames();
        List<ProductVO> list = page.getRecords().stream()
                .map(p -> toVO(p, categoryNames))
                .toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    public ProductDetailVO detail(Long id) {
        Product product = getById(id);
        if (product == null || product.getStatus() == null || product.getStatus() != 1) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在或已下架");
        }
        ProductDetailVO vo = new ProductDetailVO();
        BeanUtils.copyProperties(product, vo);
        vo.setImages(parseImages(product.getImagesJson()));
        vo.setCategoryName(categoryNames().get(product.getCategoryId()));
        return vo;
    }

    @Transactional
    public void saveProduct(ProductFormDTO dto) {
        Product product = new Product();
        BeanUtils.copyProperties(dto, product);
        product.setImagesJson(toJson(dto.getImages()));
        product.setSold(0);
        save(product);
    }

    @Transactional
    public void updateProduct(Long id, ProductFormDTO dto) {
        Product old = getById(id);
        if (old == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在");
        }
        Product product = new Product();
        BeanUtils.copyProperties(dto, product);
        product.setId(id);
        product.setImagesJson(toJson(dto.getImages()));
        updateById(product);
    }

    @Transactional
    public void changeStatus(Long id, Integer status) {
        Product product = getById(id);
        if (product == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在");
        }
        lambdaUpdate().set(Product::getStatus, status).eq(Product::getId, id).update();
    }

    private ProductVO toVO(Product p, Map<Long, String> categoryNames) {
        ProductVO vo = new ProductVO();
        BeanUtils.copyProperties(p, vo);
        vo.setCategoryName(categoryNames.get(p.getCategoryId()));
        return vo;
    }

    private Map<Long, String> categoryNames() {
        return categoryMapper.selectList(null).stream()
                .collect(Collectors.toMap(ProductCategory::getId, ProductCategory::getName, (a, b) -> a));
    }

    private List<String> parseImages(String json) {
        if (!StringUtils.hasText(json)) {
            return List.of();
        }
        try {
            return objectMapper.readValue(json, new TypeReference<>() {
            });
        } catch (Exception e) {
            return List.of();
        }
    }

    private String toJson(List<String> images) {
        try {
            return objectMapper.writeValueAsString(images == null ? List.of() : images);
        } catch (Exception e) {
            return "[]";
        }
    }
}
