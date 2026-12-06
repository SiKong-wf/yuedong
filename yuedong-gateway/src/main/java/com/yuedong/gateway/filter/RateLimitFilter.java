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
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;

/**
 * 基于 Redis Lua 的原子固定窗口限流过滤器。
 *
 * <p>按真实客户端 IP 计数：登录接口每分钟 5 次，其他接口每分钟 120 次；
 * 在单条 Lua 脚本中原子完成自增与设置 TTL（并对无 TTL 的残留键自愈续期），彻底避免断连导致永久 429。
 * Redis 异常时选择放行（fail-open），避免限流组件故障拖垮整个网关；
 * /actuator 路径不参与限流。</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class RateLimitFilter implements GlobalFilter, Ordered {

    private static final RedisScript<Long> RATE_LIMIT_SCRIPT = RedisScript.of(
            "local current = redis.call('INCR', KEYS[1])\n"
                    + "if current == 1 or redis.call('TTL', KEYS[1]) < 0 then\n"
                    + "    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))\n"
                    + "end\n"
                    + "return current",
            Long.class);

    private static final String WINDOW_SECONDS = "60";

    private final ReactiveStringRedisTemplate redisTemplate;

    @Value("${yuedong.rate-limit.enabled:true}")
    private boolean enabled = true;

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
        return redisTemplate.execute(RATE_LIMIT_SCRIPT, List.of(key), List.of(WINDOW_SECONDS))
                .next()
                .defaultIfEmpty(0L)
                .flatMap(count -> count > limit ? write429(exchange) : chain.filter(exchange))
                .onErrorResume(e -> {
                    // Redis 不可用时不要让业务完全不可用，只记录日志并放行
                    log.warn("限流检查失败，放行请求：{}", e.getMessage());
                    return chain.filter(exchange);
                });
    }

    /**
     * 获取客户端真实 IP：优先解析反向代理透传的 X-Forwarded-For 首跳或 X-Real-IP，回退连接地址。
     */
    private String clientIp(ServerHttpRequest request) {
        String xff = request.getHeaders().getFirst("X-Forwarded-For");
        if (StringUtils.hasText(xff)) {
            int commaIdx = xff.indexOf(',');
            String first = (commaIdx >= 0 ? xff.substring(0, commaIdx) : xff).trim();
            if (StringUtils.hasText(first) && !"unknown".equalsIgnoreCase(first)) {
                return first;
            }
        }
        String realIp = request.getHeaders().getFirst("X-Real-IP");
        if (StringUtils.hasText(realIp) && !"unknown".equalsIgnoreCase(realIp.trim())) {
            return realIp.trim();
        }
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
