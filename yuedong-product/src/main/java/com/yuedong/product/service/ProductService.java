/*
 * 职责：商品域业务逻辑，覆盖分类查询、商品分页与详情、管理端商品新增/编辑/上下架。
 * 所属层：service
 * 被谁调用：ProductController（前台只读）、AdminProductController（后台维护）；OrderService 直接读商品表
 * 依赖：ProductMapper、ProductCategoryMapper、ObjectMapper；依赖 MyBatis-Plus ServiceImpl 与分页插件
 */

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

/**
 * 商品服务，提供分类查询、商品分页与详情、以及管理端商品维护。
 *
 * <p>继承 MyBatis-Plus 的 ServiceImpl，可直接使用 getById/save/updateById 与 lambdaQuery/lambdaUpdate；
 * 所有写方法都标注 @Transactional，运行期异常时整体回滚。</p>
 *
 * <p>关键约束：前台（非管理端）查询一律限定 status = 1，下架商品不允许被用户看到或下单。</p>
 */
@Service
@RequiredArgsConstructor
public class ProductService extends ServiceImpl<ProductMapper, Product> {

    private final ProductCategoryMapper categoryMapper;
    private final ObjectMapper objectMapper;

    /**
     * 查询前台可见的商品分类，按 sort 升序，仅含 status = 1 的分类。
     */
    public List<ProductCategory> categories() {
        return categoryMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<ProductCategory>()
                        .eq(ProductCategory::getStatus, 1)
                        .orderByAsc(ProductCategory::getSort));
    }

    /**
     * 分页查询商品列表，按创建时间倒序。
     *
     * <p>前台（admin = false）固定只查上架商品；后台（admin = true）可按 status 过滤，为空则查全部。
     * 条件均为空时对应 where 片段不会拼接，减少无用索引扫描。</p>
     *
     * <p>分类名通过一次分类表查询构造的 Map 回填，避免逐条查库。</p>
     *
     * @param admin 是否管理端查询
     * @return 分页结果，含总条数、总页数与当前页列表
     */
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

    /**
     * 查询商品详情，并把 imagesJson 解析为图片地址数组。
     *
     * <p>商品不存在或已下架统一抛 PRODUCT_NOT_FOUND，前台不应看到下架商品的详情。</p>
     */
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

    /**
     * 新增商品：销量强制置 0，轮播图数组序列化为 JSON 写入 imagesJson。
     */
    @Transactional
    public void saveProduct(ProductFormDTO dto) {
        Product product = new Product();
        BeanUtils.copyProperties(dto, product);
        product.setImagesJson(toJson(dto.getImages()));
        product.setSold(0);
        save(product);
    }

    /**
     * 编辑商品：以路径 id 为准更新表单字段，商品不存在时抛 PRODUCT_NOT_FOUND。
     *
     * <p>注意：库存按表单值直接覆盖，与下单扣减 SQL 不同源，仅用于运营修正。</p>
     */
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

    /**
     * 修改商品上下架状态（0 下架 / 1 上架），商品不存在时抛 PRODUCT_NOT_FOUND。
     */
    @Transactional
    public void changeStatus(Long id, Integer status) {
        Product product = getById(id);
        if (product == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在");
        }
        lambdaUpdate().set(Product::getStatus, status).eq(Product::getId, id).update();
    }

    /**
     * 实体转列表项 VO，并回填分类名称。
     */
    private ProductVO toVO(Product p, Map<Long, String> categoryNames) {
        ProductVO vo = new ProductVO();
        BeanUtils.copyProperties(p, vo);
        vo.setCategoryName(categoryNames.get(p.getCategoryId()));
        return vo;
    }

    /**
     * 一次性加载全部分类的 id → 名称映射，供列表与详情回填分类名。
     *
     * <p>合并函数 (a, b) -&gt; a 用于忽略重复 id，避免 toMap 抛重复键异常。</p>
     */
    private Map<Long, String> categoryNames() {
        return categoryMapper.selectList(null).stream()
                .collect(Collectors.toMap(ProductCategory::getId, ProductCategory::getName, (a, b) -> a));
    }

    /**
     * 把 images_json 解析为图片地址列表；为空或解析失败时返回空列表，不影响详情接口可用性。
     */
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

    /**
     * 把轮播图列表序列化为 JSON 字符串；null 按空数组处理，序列化失败时回落为 "[]"。
     */
    private String toJson(List<String> images) {
        try {
            return objectMapper.writeValueAsString(images == null ? List.of() : images);
        } catch (Exception e) {
            return "[]";
        }
    }
}
