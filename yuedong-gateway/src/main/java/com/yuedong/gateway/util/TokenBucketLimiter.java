/*
 * 文件说明：基于 Redis Lua 的令牌桶与并发槽位执行器 TokenBucketLimiter。
 * 所属层：yuedong-gateway 限流核心组件。
 * 被调用方：EdgeRateLimitFilter、RateLimitFilter。
 * 依赖：ReactiveStringRedisTemplate。
 */
package com.yuedong.gateway.util;

import com.yuedong.gateway.config.RateLimitProperties.BucketRule;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.util.List;

/**
 * Redis Lua 原子令牌桶与并发槽位限流器。
 *
 * <p>提供两类原子原语：
 * 1. {@link #tryConsume}：令牌桶算法，允许合理突发、平滑补充速率，消除固定窗口 2 倍边界突刺；
 * 2. {@link #tryAcquireConcurrency} / {@link #releaseConcurrency}：基于 ZSet 的自动过期并发槽位控制，
 *    用于限制单用户同时进行的 AI SSE 对话数，即使节点异常宕机也能自动清理残留槽位。</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class TokenBucketLimiter {

    /**
     * 原子令牌桶 Lua 脚本：返回 {allowed(0/1), remainingTokens, retryAfterMs}。
     */
    @SuppressWarnings("rawtypes")
    private static final RedisScript<List> TOKEN_BUCKET_SCRIPT = RedisScript.of(
            "local key = KEYS[1]\n"
                    + "local capacity = tonumber(ARGV[1])\n"
                    + "local refill_rate = tonumber(ARGV[2])\n"
                    + "local now_ms = tonumber(ARGV[3])\n"
                    + "local requested = tonumber(ARGV[4])\n"
                    + "local ttl_sec = tonumber(ARGV[5])\n"
                    + "local data = redis.call('HMGET', key, 'tokens', 'ts')\n"
                    + "local tokens = tonumber(data[1])\n"
                    + "local last_ts = tonumber(data[2])\n"
                    + "if tokens == nil or last_ts == nil then\n"
                    + "    tokens = capacity\n"
                    + "    last_ts = now_ms\n"
                    + "else\n"
                    + "    local delta_ms = math.max(0, now_ms - last_ts)\n"
                    + "    tokens = math.min(capacity, tokens + (delta_ms / 1000.0) * refill_rate)\n"
                    + "    last_ts = now_ms\n"
                    + "end\n"
                    + "local allowed = 0\n"
                    + "local retry_after_ms = 0\n"
                    + "if tokens >= requested then\n"
                    + "    tokens = tokens - requested\n"
                    + "    allowed = 1\n"
                    + "else\n"
                    + "    local deficit = requested - tokens\n"
                    + "    if refill_rate > 0 then\n"
                    + "        retry_after_ms = math.ceil((deficit / refill_rate) * 1000.0)\n"
                    + "    else\n"
                    + "        retry_after_ms = ttl_sec * 1000\n"
                    + "    end\n"
                    + "end\n"
                    + "redis.call('HMSET', key, 'tokens', string.format('%.6f', tokens), 'ts', tostring(last_ts))\n"
                    + "redis.call('EXPIRE', key, ttl_sec)\n"
                    + "return {allowed, math.floor(tokens), retry_after_ms}",
            List.class);

    /**
     * 原子并发槽位获取脚本（ZSet 滑动清理过期成员）：返回 1 表示占用成功，0 表示已达并发上限。
     */
    private static final RedisScript<Long> CONCURRENCY_ACQUIRE_SCRIPT = RedisScript.of(
            "local key = KEYS[1]\n"
                    + "local now_ms = tonumber(ARGV[1])\n"
                    + "local max_conc = tonumber(ARGV[2])\n"
                    + "local member = ARGV[3]\n"
                    + "local expire_at_ms = tonumber(ARGV[4])\n"
                    + "local ttl_sec = tonumber(ARGV[5])\n"
                    + "redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms)\n"
                    + "if redis.call('ZCARD', key) >= max_conc then\n"
                    + "    return 0\n"
                    + "end\n"
                    + "redis.call('ZADD', key, expire_at_ms, member)\n"
                    + "redis.call('EXPIRE', key, ttl_sec)\n"
                    + "return 1",
            Long.class);

    private final ReactiveStringRedisTemplate redisTemplate;

    /**
     * 尝试消耗 1 枚令牌；Redis 不可用时 fail-open 放行并记录告警日志。
     */
    public Mono<Decision> tryConsume(String key, BucketRule rule) {
        if (rule == null || rule.getCapacity() <= 0 || rule.getRefillPerSecond() <= 0) {
            return Mono.just(Decision.allowed(0, 0));
        }
        long nowMs = System.currentTimeMillis();
        long fullRefillSeconds = (long) Math.ceil(rule.getCapacity() / rule.getRefillPerSecond());
        long ttlSeconds = Math.max(60L, Math.min(86400L, fullRefillSeconds * 2L));

        return redisTemplate.execute(
                        TOKEN_BUCKET_SCRIPT,
                        List.of(key),
                        List.of(
                                String.valueOf(rule.getCapacity()),
                                String.valueOf(rule.getRefillPerSecond()),
                                String.valueOf(nowMs),
                                "1",
                                String.valueOf(ttlSeconds)))
                .next()
                .map(raw -> parseDecision(raw, rule.getCapacity()))
                .defaultIfEmpty(Decision.allowed(rule.getCapacity(), rule.getCapacity()))
                .onErrorResume(e -> {
                    log.warn("令牌桶限流检查失败，降级放行，key={}：{}", key, e.getMessage());
                    return Mono.just(Decision.allowed(rule.getCapacity(), rule.getCapacity()));
                });
    }

    /**
     * 尝试获取一个并发槽位；Redis 不可用时 fail-open 返回 true。
     */
    public Mono<Boolean> tryAcquireConcurrency(String key, int maxConcurrent, String requestId, int ttlSeconds) {
        if (maxConcurrent <= 0) {
            return Mono.just(true);
        }
        long nowMs = System.currentTimeMillis();
        int safeTtl = Math.max(10, ttlSeconds);
        long expireAtMs = nowMs + safeTtl * 1000L;
        return redisTemplate.execute(
                        CONCURRENCY_ACQUIRE_SCRIPT,
                        List.of(key),
                        List.of(
                                String.valueOf(nowMs),
                                String.valueOf(maxConcurrent),
                                requestId,
                                String.valueOf(expireAtMs),
                                String.valueOf(safeTtl + 10)))
                .next()
                .map(res -> res != null && res == 1L)
                .defaultIfEmpty(true)
                .onErrorResume(e -> {
                    log.warn("并发槽位检查失败，降级放行，key={}：{}", key, e.getMessage());
                    return Mono.just(true);
                });
    }

    /**
     * 释放并发槽位（忽略异常，避免影响主响应）。
     */
    public void releaseConcurrency(String key, String requestId) {
        redisTemplate.opsForZSet().remove(key, requestId)
                .onErrorResume(e -> {
                    log.warn("释放并发槽位失败，key={}：{}", key, e.getMessage());
                    return Mono.empty();
                })
                .subscribe();
    }

    /**
     * 为放行或拦截的响应写入标准限流头。
     */
    public static void applyRateLimitHeaders(ServerWebExchange exchange, Decision decision) {
        if (decision == null || decision.limit() <= 0) {
            return;
        }
        var headers = exchange.getResponse().getHeaders();
        headers.set("X-RateLimit-Limit", String.valueOf(decision.limit()));
        headers.set("X-RateLimit-Remaining", String.valueOf(Math.max(0, decision.remaining())));
        if (!decision.allowed()) {
            long retryAfterSec = Math.max(1L, (decision.retryAfterMs() + 999L) / 1000L);
            headers.set("Retry-After", String.valueOf(retryAfterSec));
            headers.set("X-RateLimit-Reset", String.valueOf((System.currentTimeMillis() / 1000L) + retryAfterSec));
        }
    }

    /**
     * 写入统一格式 429 JSON 响应（code=42900）及 Retry-After 响应头。
     */
    public static Mono<Void> writeTooManyRequests(ServerWebExchange exchange, long retryAfterSeconds, String msg) {
        long safeRetry = Math.max(1L, retryAfterSeconds);
        var response = exchange.getResponse();
        response.setStatusCode(HttpStatus.TOO_MANY_REQUESTS);
        response.getHeaders().setContentType(MediaType.APPLICATION_JSON);
        if (!response.getHeaders().containsKey("Retry-After")) {
            response.getHeaders().set("Retry-After", String.valueOf(safeRetry));
        }
        String body = "{\"code\":42900,\"msg\":\"" + msg + "\",\"data\":null}";
        DataBuffer buffer = response.bufferFactory().wrap(body.getBytes(StandardCharsets.UTF_8));
        return response.writeWith(Mono.just(buffer));
    }

    private Decision parseDecision(List<?> raw, int limit) {
        if (raw == null || raw.size() < 3) {
            return Decision.allowed(limit, limit);
        }
        long allowed = toLong(raw.get(0), 1L);
        long remaining = toLong(raw.get(1), limit);
        long retryAfterMs = toLong(raw.get(2), 0L);
        return new Decision(allowed == 1L, limit, remaining, retryAfterMs);
    }

    private long toLong(Object value, long fallback) {
        if (value instanceof Number num) {
            return num.longValue();
        }
        if (value != null) {
            try {
                return Long.parseLong(value.toString());
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        return fallback;
    }

    /**
     * 令牌桶单次判定结果。
     */
    public record Decision(boolean allowed, int limit, long remaining, long retryAfterMs) {
        public static Decision allowed(int limit, long remaining) {
            return new Decision(true, limit, remaining, 0L);
        }

        public long retryAfterSeconds() {
            return Math.max(1L, (retryAfterMs + 999L) / 1000L);
        }
    }
}
