/*
 * 职责：约束商品实体与出入参模型只保留交易和基础展示字段。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Product、ProductFormDTO、ProductVO、ProductDetailVO 的反射元数据
 */

package com.yuedong.product.domain;

import com.yuedong.product.domain.dto.ProductFormDTO;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.vo.ProductDetailVO;
import com.yuedong.product.domain.vo.ProductVO;
import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 商品模型字段契约测试。
 *
 * <p>副标题与轮播图属于未采用的展示扩展，实体、表单和响应模型都不应继续暴露这些字段，
 * 避免数据库、接口和前端三处模型再次漂移。</p>
 */
class ProductSchemaContractTest {

    private static final List<Class<?>> PRODUCT_MODELS = List.of(
            Product.class, ProductFormDTO.class, ProductVO.class, ProductDetailVO.class);

    private static final Set<String> REMOVED_PROPERTIES = Set.of(
            "subtitle", "images", "imagesjson");

    @Test
    void productModelsShouldNotExposeRemovedDisplayProperties() {
        for (Class<?> model : PRODUCT_MODELS) {
            Set<String> properties = Arrays.stream(model.getDeclaredFields())
                    .map(field -> field.getName().toLowerCase(Locale.ROOT))
                    .collect(Collectors.toSet());
            assertTrue(properties.stream().noneMatch(REMOVED_PROPERTIES::contains),
                    () -> model.getSimpleName() + " 仍包含已删除的展示字段");
        }
    }

    @Test
    void productModelsShouldKeepCoreCommerceProperties() {
        for (Class<?> model : PRODUCT_MODELS) {
            Set<String> properties = Arrays.stream(model.getDeclaredFields())
                    .map(field -> field.getName().toLowerCase(Locale.ROOT))
                    .collect(Collectors.toSet());
            assertTrue(properties.containsAll(Set.of("name", "price", "stock", "coverurl")),
                    () -> model.getSimpleName() + " 缺少商品基础字段");
        }
    }
}
