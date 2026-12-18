/*
 * 文件说明：身份优先分级限流过滤器 RateLimitFilter。
 * 所属层：yuedong-gateway 全局过滤器（WebFlux）。
 * 被调用方：Spring Cloud Gateway 过滤链，在 JwtAuthFilter（-200）之后执行（order -100）。
 * 依赖：TokenBucketLimiter、RateLimitProperties、ClientIpResolver。
 */
package com.yuedong.gateway.filter;

import com.yuedong.gateway.config.RateLimitProperties;
import com.yuedong.gateway.config.RateLimitProperties.BucketRule;
import com.yuedong.gateway.util.ClientIpResolver;
import com.yuedong.gateway.util.TokenBucketLimiter;
import lombok.RequiredArgsConstructor;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.http.HttpMethod;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.util.UUID;
import java.util.regex.Pattern;

/**
 * Layer 3 身份优先分级令牌桶限流过滤器（order = -100）。
 *
 * <p>在 {@link JwtAuthFilter} 注入可信 {@code X-User-Id} 后执行：
 * 1. 已登录请求默认按 {@code user:{userId}} 限流，彻底消除公司 NAT 共享 IP 误伤与 AI Agent 回调争抢同一内网 IP 的问题；
 * 2. 匿名请求及登录/注册接口按可信 {@code ip:{clientIp}} 限流；
 * 3. 按接口成本分 6 个独立令牌桶（login / register / ai / poll / read / api），
 *    其中 AI 教练对话额外叠加基于 Redis ZSet 的单用户并发流上限控制；
 * 4. 统一返回标准限流响应头（X-RateLimit-Limit / X-RateLimit-Remaining / Retry-After / X-RateLimit-Reset）。</p>
 */
@Component
@RequiredArgsConstructor
public class RateLimitFilter implements GlobalFilter, Ordered {

    private static final Pattern SECKILL_RESULT_PATH = Pattern.compile("^/api/seckill/orders/[^/]+/result$");
    private static final Pattern COUPON_RECEIPT_PATH = Pattern.compile("^/api/user-coupons/receipts/[^/]+$");

    private final TokenBucketLimiter limiter;
    private final RateLimitProperties properties;

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        if (!properties.isEnabled()) {
            return chain.filter(exchange);
        }
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getURI().getPath();
        HttpMethod method = request.getMethod();
        if (path.startsWith("/actuator") || method == HttpMethod.OPTIONS) {
            return chain.filter(exchange);
        }

        String userId = request.getHeaders().getFirst("X-User-Id");
        String clientIp = ClientIpResolver.resolve(request, properties.getTrustedProxies());
        RoutePolicy policy = resolvePolicy(path, method, userId, clientIp);

        String bucketKey = "yuedong:rate:" + policy.group() + ":" + policy.dimension();
        return limiter.tryConsume(bucketKey, policy.rule())
                .flatMap(decision -> {
                    TokenBucketLimiter.applyRateLimitHeaders(exchange, decision);
                    if (!decision.allowed()) {
                        return TokenBucketLimiter.writeTooManyRequests(
                                exchange, decision.retryAfterSeconds(), policy.rejectMessage());
                    }
                    if (policy.checkAiConcurrency()) {
                        return guardAiConcurrency(exchange, chain, policy.dimension());
                    }
                    return chain.filter(exchange);
                });
    }

    private Mono<Void> guardAiConcurrency(ServerWebExchange exchange, GatewayFilterChain chain, String dimension) {
        int maxConcurrent = properties.getAiMaxConcurrent();
        if (maxConcurrent <= 0) {
            return chain.filter(exchange);
        }
        String concKey = "yuedong:rate:ai:conc:" + dimension;
        String requestId = UUID.randomUUID().toString();
        return limiter.tryAcquireConcurrency(concKey, maxConcurrent, requestId, properties.getAiConcurrentTtlSeconds())
                .flatMap(acquired -> {
                    if (!acquired) {
                        return TokenBucketLimiter.writeTooManyRequests(
                                exchange, 3L, "AI 教练正在回复您的上一个问题，请稍后再试");
                    }
                    return Mono.defer(() -> chain.filter(exchange))
                            .doFinally(signal -> limiter.releaseConcurrency(concKey, requestId));
                });
    }

    private RoutePolicy resolvePolicy(String path, HttpMethod method, String userId, String clientIp) {
        boolean isPost = method == HttpMethod.POST;
        boolean isGet = method == HttpMethod.GET;

        if (isPost && "/api/auth/login".equals(path)) {
            // 登录按可信 IP 做宽松令牌桶，防暴力猜密码由 yuedong-user 按用户名连续失败锁定承担
            return new RoutePolicy("login", "ip:" + clientIp, properties.getLogin(), false, "登录请求过于频繁，请稍后再试");
        }
        if (isPost && "/api/auth/register".equals(path)) {
            return new RoutePolicy("register", "ip:" + clientIp, properties.getRegister(), false, "注册请求过于频繁，请稍后再试");
        }

        String identityDim = StringUtils.hasText(userId) ? ("user:" + userId) : ("ip:" + clientIp);

        if (isPost && ("/agent/chat/stream".equals(path) || "/agent/chat".equals(path))) {
            return new RoutePolicy("ai", identityDim, properties.getAiChat(), true, "AI 教练提问过于频繁，请稍后再试");
        }
        if (isGet && (SECKILL_RESULT_PATH.matcher(path).matches() || COUPON_RECEIPT_PATH.matcher(path).matches())) {
            return new RoutePolicy("poll", identityDim, properties.getPoll(), false, "结果查询过于频繁，请稍后再试");
        }
        if (isGet) {
            return new RoutePolicy("read", identityDim, properties.getRead(), false, "请求过于频繁，请稍后再试");
        }
        return new RoutePolicy("api", identityDim, properties.getApi(), false, "请求过于频繁，请稍后再试");
    }

    @Override
    public int getOrder() {
        return -100;
    }

    private record RoutePolicy(
            String group,
            String dimension,
            BucketRule rule,
            boolean checkAiConcurrency,
            String rejectMessage) {
    }
}
