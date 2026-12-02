/*
 * 文件说明：秒杀下单按用户+活动维度限流过滤器 SeckillRateLimitFilter。
 * 所属层：yuedong-gateway 全局过滤器（WebFlux）。
 * 被调用方：Spring Cloud Gateway 过滤链，在 JwtAuthFilter（-100）之后执行（order -50）。
 * 依赖：ReactiveStringRedisTemplate、JwtAuthFilter 注入的 X-User-Id 请求头。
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
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 秒杀抢购接口精细限流过滤器（userId + seckillId 维度）。
 *
 * <p>同一用户针对同一场秒杀活动在冷却窗口（默认 2 秒）内仅允许发起 1 次抢购请求，
 * 避免单账号连点脚本压垮后端，同时避免同一出口 IP 下的正常用户互相误伤。</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class SeckillRateLimitFilter implements GlobalFilter, Ordered {

    private static final Pattern SECKILL_ORDER_PATH = Pattern.compile("^/api/seckill/([^/]+)/order$");

    private final ReactiveStringRedisTemplate redisTemplate;

    @Value("${yuedong.rate-limit.enabled:true}")
    private boolean enabled = true;

    @Value("${yuedong.rate-limit.seckill-cooldown-seconds:2}")
    private long cooldownSeconds = 2L;

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        if (!enabled || cooldownSeconds <= 0) {
            return chain.filter(exchange);
        }
        ServerHttpRequest request = exchange.getRequest();
        if (request.getMethod() != HttpMethod.POST) {
            return chain.filter(exchange);
        }
        Matcher matcher = SECKILL_ORDER_PATH.matcher(request.getURI().getPath());
        if (!matcher.matches()) {
            return chain.filter(exchange);
        }
        String userId = request.getHeaders().getFirst("X-User-Id");
        if (!StringUtils.hasText(userId)) {
            return chain.filter(exchange);
        }
        String seckillId = matcher.group(1);
        String key = "yuedong:rate:seckill:" + userId + ":" + seckillId;
        return redisTemplate.opsForValue()
                .setIfAbsent(key, "1", Duration.ofSeconds(cooldownSeconds))
                .flatMap(acquired -> Boolean.FALSE.equals(acquired)
                        ? writeTooFrequent(exchange)
                        : chain.filter(exchange))
                .onErrorResume(e -> {
                    log.warn("秒杀用户限流检查失败，放行请求：{}", e.getMessage());
                    return chain.filter(exchange);
                });
    }

    private Mono<Void> writeTooFrequent(ServerWebExchange exchange) {
        exchange.getResponse().setStatusCode(HttpStatus.TOO_MANY_REQUESTS);
        exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
        String body = "{\"code\":42900,\"msg\":\"点击过于频繁，请稍后再试\",\"data\":null}";
        DataBuffer buffer = exchange.getResponse().bufferFactory()
                .wrap(body.getBytes(StandardCharsets.UTF_8));
        return exchange.getResponse().writeWith(Mono.just(buffer));
    }

    @Override
    public int getOrder() {
        return -50;
    }
}
