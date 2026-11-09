/*
 * 文件说明：限流过滤器 RateLimitFilter。
 * 所属层：yuedong-gateway 全局过滤器（WebFlux）。
 * 被调用方：Spring Cloud Gateway 过滤链，最先执行（order -200）。
 * 依赖：ReactiveStringRedisTemplate、yuedong.rate-limit.enabled 配置。
 */
package com.yuedong.gateway.filter;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;

/**
 * 基于 Redis 的固定窗口限流过滤器。
 *
 * <p>按客户端 IP 计数：登录接口每分钟 5 次，其他接口每分钟 120 次；
 * key 首次自增时设置 1 分钟过期，形成固定窗口。
 * Redis 异常时选择放行（fail-open），避免限流组件故障拖垮整个网关；
 * /actuator 路径不参与限流。</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class RateLimitFilter implements GlobalFilter, Ordered {

    private final ReactiveStringRedisTemplate redisTemplate;

    @Value("${yuedong.rate-limit.enabled:true}")
    private boolean enabled;

    /**
     * 统计访问次数并判断是否超过限额，超限返回 429。
     */
    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        if (!enabled) {
            return chain.filter(exchange);
        }
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getURI().getPath();
        if (path.startsWith("/actuator")) {
            return chain.filter(exchange);
        }
        String ip = clientIp(request);
        // 登录接口单独收紧限额，key 前缀区分 login 与普通 api 两类窗口
        boolean login = "/api/auth/login".equals(path);
        int limit = login ? 5 : 120;
        String key = "yuedong:rate:" + (login ? "login:" : "api:") + ip;
        return redisTemplate.opsForValue().increment(key)
                .flatMap(count -> {
                    if (count == null) {
                        return chain.filter(exchange);
                    }
                    // 窗口首次计数时设置 1 分钟过期，后续计数不再刷新过期时间
                    Mono<Boolean> expire = count == 1
                            ? redisTemplate.expire(key, Duration.ofMinutes(1))
                            : Mono.just(true);
                    return expire.then(Mono.defer(() ->
                            count > limit ? write429(exchange) : chain.filter(exchange)));
                })
                .onErrorResume(e -> {
                    // Redis 不可用时不要让业务完全不可用，只记录日志并放行
                    log.warn("限流检查失败，放行请求：{}", e.getMessage());
                    return chain.filter(exchange);
                });
    }

    /**
     * 获取客户端 IP；无法获取时返回 unknown，此类请求共享同一限流窗口。
     */
    private String clientIp(ServerHttpRequest request) {
        InetSocketAddress address = request.getRemoteAddress();
        if (address == null || address.getAddress() == null) {
            return "unknown";
        }
        return address.getAddress().getHostAddress();
    }

    /**
     * 返回 429 统一格式 JSON 响应（code=42900）。
     */
    private Mono<Void> write429(ServerWebExchange exchange) {
        exchange.getResponse().setStatusCode(HttpStatus.TOO_MANY_REQUESTS);
        exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
        String body = "{\"code\":42900,\"msg\":\"请求过于频繁，请稍后再试\",\"data\":null}";
        DataBuffer buffer = exchange.getResponse().bufferFactory()
                .wrap(body.getBytes(StandardCharsets.UTF_8));
        return exchange.getResponse().writeWith(Mono.just(buffer));
    }

    /**
     * 过滤器顺序：-200，先于 JWT 认证（-100）执行，尽早拦截超限请求。
     */
    @Override
    public int getOrder() {
        return -200;
    }
}
