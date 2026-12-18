/*
 * 文件说明：高并发抢购（秒杀下单 + 优惠券领取）用户级冷却限流过滤器 SeckillRateLimitFilter。
 * 所属层：yuedong-gateway 全局过滤器（WebFlux）。
 * 被调用方：Spring Cloud Gateway 过滤链，在 RateLimitFilter（-100）之后执行（order -50）。
 * 依赖：ReactiveStringRedisTemplate、RateLimitProperties、JwtAuthFilter 注入的 X-User-Id 请求头。
 */
package com.yuedong.gateway.filter;

import com.yuedong.gateway.config.RateLimitProperties;
import com.yuedong.gateway.util.TokenBucketLimiter;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpMethod;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Layer 4 秒杀下单与领券抢购精细冷却限流过滤器（userId + targetId 维度，order = -50）。
 *
 * <p>覆盖两类高并发抢购写接口：
 * 1. {@code POST /api/seckill/{seckillId}/order}：单用户单场秒杀冷却（默认 2 秒）；
 * 2. {@code POST /api/user-coupons/{couponId}/receive}：单用户单张券冷却（默认 2 秒）。
 * 避免单账号连点脚本压垮后端，拦截时返回标准 Retry-After 响应头。</p>
 */
@Slf4j
@Component
public class SeckillRateLimitFilter implements GlobalFilter, Ordered {

    private static final Pattern SECKILL_ORDER_PATH = Pattern.compile("^/api/seckill/([^/]+)/order$");
    private static final Pattern COUPON_RECEIVE_PATH = Pattern.compile("^/api/user-coupons/([^/]+)/receive$");

    private final ReactiveStringRedisTemplate redisTemplate;
    private final RateLimitProperties properties;

    public SeckillRateLimitFilter(ReactiveStringRedisTemplate redisTemplate) {
        this(redisTemplate, new RateLimitProperties());
    }

    @Autowired
    public SeckillRateLimitFilter(ReactiveStringRedisTemplate redisTemplate, RateLimitProperties properties) {
        this.redisTemplate = redisTemplate;
        this.properties = properties;
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        if (!properties.isEnabled()) {
            return chain.filter(exchange);
        }
        ServerHttpRequest request = exchange.getRequest();
        if (request.getMethod() != HttpMethod.POST) {
            return chain.filter(exchange);
        }
        String path = request.getURI().getPath();
        String kind;
        String targetId;
        long cooldownSeconds;

        Matcher seckillMatcher = SECKILL_ORDER_PATH.matcher(path);
        if (seckillMatcher.matches()) {
            kind = "seckill";
            targetId = seckillMatcher.group(1);
            cooldownSeconds = properties.getSeckillCooldownSeconds();
        } else {
            Matcher couponMatcher = COUPON_RECEIVE_PATH.matcher(path);
            if (!couponMatcher.matches()) {
                return chain.filter(exchange);
            }
            kind = "coupon";
            targetId = couponMatcher.group(1);
            cooldownSeconds = properties.getCouponCooldownSeconds();
        }

        if (cooldownSeconds <= 0) {
            return chain.filter(exchange);
        }
        String userId = request.getHeaders().getFirst("X-User-Id");
        if (!StringUtils.hasText(userId)) {
            return chain.filter(exchange);
        }

        String key = "yuedong:rate:" + kind + ":" + userId + ":" + targetId;
        long retryAfter = cooldownSeconds;
        return redisTemplate.opsForValue()
                .setIfAbsent(key, "1", Duration.ofSeconds(cooldownSeconds))
                .flatMap(acquired -> Boolean.FALSE.equals(acquired)
                        ? TokenBucketLimiter.writeTooManyRequests(exchange, retryAfter, "点击过于频繁，请稍后再试")
                        : chain.filter(exchange))
                .onErrorResume(e -> {
                    log.warn("抢购用户限流检查失败，放行请求，kind={}：{}", kind, e.getMessage());
                    return chain.filter(exchange);
                });
    }

    @Override
    public int getOrder() {
        return -50;
    }
}
