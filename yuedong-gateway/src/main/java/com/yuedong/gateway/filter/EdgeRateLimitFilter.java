/*
 * 文件说明：边缘宽松防洪限流过滤器 EdgeRateLimitFilter。
 * 所属层：yuedong-gateway 全局过滤器（WebFlux）。
 * 被调用方：Spring Cloud Gateway 过滤链，最先执行（order -300）。
 * 依赖：RateLimitProperties、ClientIpResolver、TokenBucketLimiter。
 */
package com.yuedong.gateway.filter;

import com.yuedong.gateway.config.RateLimitProperties;
import com.yuedong.gateway.util.ClientIpResolver;
import com.yuedong.gateway.util.TokenBucketLimiter;
import lombok.RequiredArgsConstructor;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * Layer 1 边缘宽松防洪过滤器（order = -300）。
 *
 * <p>仅以大阈值令牌桶拦截暴力洪水/DDoS，避免误伤公司办公网 NAT 正常用户；
 * 放行 /actuator/** 与 CORS 预检 OPTIONS 请求；
 * 支持通过可信内网 IP 白名单（edge-bypass-ips）或内部源令牌跳过外网 IP 防洪（如 AI Agent 回调），
 * 但跳过后仍会经过后续 JWT 认证与按 userId 的主体业务限流。</p>
 */
@Component
@RequiredArgsConstructor
public class EdgeRateLimitFilter implements GlobalFilter, Ordered {

    public static final String INTERNAL_SOURCE_HEADER = "X-Internal-Source-Token";

    private final TokenBucketLimiter limiter;
    private final RateLimitProperties properties;

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        if (!properties.isEnabled()) {
            return chain.filter(exchange);
        }
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getURI().getPath();
        if (path.startsWith("/actuator") || request.getMethod() == HttpMethod.OPTIONS) {
            return chain.filter(exchange);
        }

        // 无论是否命中白名单，外部传入的内部源令牌头均需剥离，禁止透传到下游微服务
        ServerWebExchange sanitizedExchange = exchange;
        String provided = request.getHeaders().getFirst(INTERNAL_SOURCE_HEADER);
        if (provided != null) {
            ServerHttpRequest cleaned = request.mutate()
                    .headers(headers -> headers.remove(INTERNAL_SOURCE_HEADER))
                    .build();
            sanitizedExchange = exchange.mutate().request(cleaned).build();
        }

        // 若配置了内部服务源令牌、常量时间验签通过且携带用户 Bearer Token，跳过边缘 IP 防洪（仍受 JWT 与 userId 限流约束）
        String expectedToken = properties.getInternalSourceToken();
        if (StringUtils.hasText(expectedToken) && StringUtils.hasText(provided)) {
            String auth = request.getHeaders().getFirst(HttpHeaders.AUTHORIZATION);
            boolean hasBearer = StringUtils.hasText(auth) && auth.startsWith("Bearer ");
            boolean matched = MessageDigest.isEqual(
                    expectedToken.getBytes(StandardCharsets.UTF_8),
                    provided.getBytes(StandardCharsets.UTF_8));
            if (hasBearer && matched) {
                return chain.filter(sanitizedExchange);
            }
        }

        String remoteIp = ClientIpResolver.extractRemoteIp(request);
        if (ClientIpResolver.matchesAny(remoteIp, properties.getEdgeBypassIps())) {
            return chain.filter(sanitizedExchange);
        }

        String clientIp = ClientIpResolver.resolve(request, properties.getTrustedProxies());
        if (ClientIpResolver.matchesAny(clientIp, properties.getEdgeBypassIps())) {
            return chain.filter(sanitizedExchange);
        }

        final ServerWebExchange nextExchange = sanitizedExchange;
        String key = "yuedong:rate:edge:ip:" + clientIp;
        return limiter.tryConsume(key, properties.getEdgeIp())
                .flatMap(decision -> {
                    if (!decision.allowed()) {
                        TokenBucketLimiter.applyRateLimitHeaders(nextExchange, decision);
                        return TokenBucketLimiter.writeTooManyRequests(
                                nextExchange, decision.retryAfterSeconds(), "当前网络访问过于频繁，请稍后再试");
                    }
                    return chain.filter(nextExchange);
                });
    }

    @Override
    public int getOrder() {
        return -300;
    }
}
