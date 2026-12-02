/*
 * 职责：商品域业务逻辑，覆盖分类查询、商品分页与详情、管理端商品新增/编辑/上下架。
 * 所属层：service
 * 被谁调用：ProductController（前台只读）、AdminProductController（后台维护）；OrderService 直接读商品表
 * 依赖：ProductMapper、ProductCategoryMapper、StringRedisTemplate、ObjectMapper、ProductListCacheService、ProductCacheService、CacheEvictionSupport；依赖 MyBatis-Plus ServiceImpl 与分页插件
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
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.BeanUtils;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Objects;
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
@Slf4j
@RequiredArgsConstructor
public class ProductService extends ServiceImpl<ProductMapper, Product> {

    private static final String ENABLED_CATEGORY_CACHE_KEY = "yuedong:product:categories:enabled";
    private static final Duration ENABLED_CATEGORY_CACHE_TTL = Duration.ofMinutes(30);

    private final ProductCategoryMapper categoryMapper;
    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final ProductListCacheService productListCacheService;
    private final ProductCacheService productCacheService;
    private final CacheEvictionSupport cacheEvictionSupport;

    /**
     * 查询前台可见的商品分类，按 sort 升序，仅含 status = 1 的分类。
     *
     * <p>分类列表使用 String JSON 缓存 30 分钟；Redis 不可用或缓存内容损坏时回源 MySQL，
     * 缓存故障不能影响分类接口可用性。</p>
     */
    public List<ProductCategory> categories() {
        String cachedJson = readCategoryCache();
        if (cachedJson != null) {
            try {
                return objectMapper.readValue(cachedJson, new TypeReference<List<ProductCategory>>() {
                });
            } catch (Exception e) {
                log.warn("商品分类缓存内容损坏，删除后回源 MySQL，key={}", ENABLED_CATEGORY_CACHE_KEY, e);
                deleteCategoryCacheQuietly();
            }
        }

        List<ProductCategory> result = categoryMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<ProductCategory>()
                        .eq(ProductCategory::getStatus, 1)
                        .orderByAsc(ProductCategory::getSort));
        writeCategoryCache(result);
        return result;
    }

    /**
     * 读取分类缓存；Redis 异常时返回 null，由调用方回源 MySQL。
     */
    private String readCategoryCache() {
        try {
            return redisTemplate.opsForValue().get(ENABLED_CATEGORY_CACHE_KEY);
        } catch (Exception e) {
            log.warn("读取商品分类缓存失败，回源 MySQL，key={}", ENABLED_CATEGORY_CACHE_KEY, e);
            return null;
        }
    }

    /**
     * 将分类列表回填 Redis；写入失败只记录日志，不阻塞数据库查询结果。
     */
    private void writeCategoryCache(List<ProductCategory> categories) {
        try {
            redisTemplate.opsForValue().set(
                    ENABLED_CATEGORY_CACHE_KEY,
                    objectMapper.writeValueAsString(categories),
                    ENABLED_CATEGORY_CACHE_TTL);
        } catch (Exception e) {
            log.warn("写入商品分类缓存失败，key={}", ENABLED_CATEGORY_CACHE_KEY, e);
        }
    }

    /**
     * 删除分类缓存；供后续分类新增、修改、停用或排序写路径在事务提交后调用。
     *
     * <p>当前分类由初始化 SQL 维护，服务内没有分类写接口，因此暂未接入自动失效调用点；
     * 删除失败时由 30 分钟 TTL 兜底。</p>
     */
    public void evictCategoryCache() {
        deleteCategoryCacheQuietly();
    }

    private void deleteCategoryCacheQuietly() {
        try {
            redisTemplate.delete(ENABLED_CATEGORY_CACHE_KEY);
        } catch (Exception e) {
            log.warn("删除商品分类缓存失败，key={}", ENABLED_CATEGORY_CACHE_KEY, e);
        }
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
        if (!admin && query.getCategoryId() != null && !StringUtils.hasText(query.getKeyword())) {
            List<ProductVO> allProducts = productListCacheService.getCategoryProducts(query.getCategoryId());
            return paginate(allProducts, query.pageNo(), query.pageSize());
        }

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
     * 查询上架商品详情。
     *
     * <p>详情与库存由 ProductCacheService 分别缓存后合并；商品不存在或已下架统一抛 PRODUCT_NOT_FOUND。</p>
     */
    public ProductDetailVO detail(Long id) {
        return productCacheService.getDetail(id);
    }

    /**
     * 新增商品：销量强制置 0。
     */
    @Transactional
    public void saveProduct(ProductFormDTO dto) {
        Product product = new Product();
        BeanUtils.copyProperties(dto, product);
        product.setSold(0);
        save(product);
        cacheEvictionSupport.afterCommit(() -> productListCacheService.evictCategory(dto.getCategoryId()));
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
        updateById(product);
        cacheEvictionSupport.afterCommit(() -> {
            productCacheService.evictAll(id);
            productListCacheService.evictCategory(old.getCategoryId());
            if (!Objects.equals(old.getCategoryId(), dto.getCategoryId())) {
                productListCacheService.evictCategory(dto.getCategoryId());
            }
        });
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
        cacheEvictionSupport.afterCommit(() -> {
            productCacheService.evictAll(id);
            productListCacheService.evictCategory(product.getCategoryId());
        });
    }

    /**
     * 将分类全量商品在内存中分页，保持前台分页接口结构不变。
     */
    private PageDTO<ProductVO> paginate(List<ProductVO> allProducts, int pageNo, int pageSize) {
        long total = allProducts.size();
        long pages = (total + pageSize - 1) / pageSize;
        int from = (int) Math.min((long) (pageNo - 1) * pageSize, total);
        int to = (int) Math.min(from + pageSize, total);
        List<ProductVO> pageList = from >= to ? List.of() : allProducts.subList(from, to);
        return PageDTO.of(total, pages, pageList);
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
}
