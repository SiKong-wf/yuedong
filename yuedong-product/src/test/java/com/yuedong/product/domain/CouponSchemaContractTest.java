/*
 * 职责：约束优惠券实体与出入参模型只保留无门槛与折扣券所需字段。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Coupon、CouponFormDTO、CouponVO、UserCouponVO 的反射元数据
 */

package com.yuedong.product.domain;

import com.yuedong.product.domain.dto.CouponFormDTO;
import com.yuedong.product.domain.entity.Coupon;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.domain.vo.CouponVO;
import com.yuedong.product.domain.vo.UserCouponVO;
import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 优惠券模型字段契约测试。
 *
 * <p>优惠券已精简为“无门槛 + 折扣”两种类型，实体、表单和响应模型都不应再暴露
 * thresholdAmount / maxDiscountAmount 字段；user_coupon 改由雪花主键 id 承担幂等，
 * 不再保留 requestId 字段。</p>
 */
class CouponSchemaContractTest {

    private static final List<Class<?>> COUPON_MODELS = List.of(
            Coupon.class, CouponFormDTO.class, CouponVO.class, UserCouponVO.class);

    private static final Set<String> REMOVED_PROPERTIES = Set.of(
            "thresholdamount", "maxdiscountamount");

    @Test
    void couponModelsShouldNotExposeRemovedThresholdOrCapProperties() {
        for (Class<?> model : COUPON_MODELS) {
            Set<String> properties = Arrays.stream(model.getDeclaredFields())
                    .map(field -> field.getName().toLowerCase(Locale.ROOT))
                    .collect(Collectors.toSet());
            assertTrue(properties.stream().noneMatch(REMOVED_PROPERTIES::contains),
                    () -> model.getSimpleName() + " 仍包含已删除的门槛或封顶字段");
        }
    }

    @Test
    void couponTemplateModelsShouldNotExposeFixedTermProperties() {
        Set<String> fixedTermProps = Set.of("termbegintime", "termendtime");
        for (Class<?> model : List.of(Coupon.class, CouponFormDTO.class, CouponVO.class)) {
            Set<String> properties = Arrays.stream(model.getDeclaredFields())
                    .map(field -> field.getName().toLowerCase(Locale.ROOT))
                    .collect(Collectors.toSet());
            assertTrue(properties.stream().noneMatch(fixedTermProps::contains),
                    () -> model.getSimpleName() + " 不应包含固定有效期字段 termBeginTime / termEndTime");
        }
        Set<String> userCouponProps = Arrays.stream(UserCoupon.class.getDeclaredFields())
                .map(field -> field.getName().toLowerCase(Locale.ROOT))
                .collect(Collectors.toSet());
        assertTrue(userCouponProps.containsAll(fixedTermProps), "UserCoupon 必须保留实际生效与失效时间字段");
    }

    @Test
    void userCouponShouldUsePrimaryKeyInsteadOfRequestId() {
        Set<String> properties = Arrays.stream(UserCoupon.class.getDeclaredFields())
                .map(field -> field.getName().toLowerCase(Locale.ROOT))
                .collect(Collectors.toSet());
        assertTrue(properties.contains("id"), "UserCoupon 缺少主键 id 字段");
        assertTrue(!properties.contains("requestid"), "UserCoupon 不应再包含 requestId 字段");
    }
}
