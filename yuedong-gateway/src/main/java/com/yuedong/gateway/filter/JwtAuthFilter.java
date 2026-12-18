/*
 * 文件说明：JWT 认证过滤器 JwtAuthFilter。
 * 所属层：yuedong-gateway 全局过滤器（WebFlux）。
 * 被调用方：Spring Cloud Gateway 过滤链，所有路由请求都会经过。
 * 依赖：JwtProperties、JwtUtils（common）、application.yml 路由配置。
 */
package com.yuedong.gateway.filter;

import com.yuedong.common.util.JwtUtils;
import com.yuedong.gateway.config.JwtProperties;
import io.jsonwebtoken.Claims;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.util.Date;

/**
 * 全局 JWT 认证过滤器。
 *
 * <p>处理流程：
 * 1. 先无条件剥离客户端可能伪造的 X-User-Id / X-Username / X-User-Role 请求头；
 * 2. 无 Bearer token 时，公开路径按匿名请求放行，受保护路径返回 401；
 * 3. 有 Bearer token 时，校验签名、有效期及 Redis 账号吊销水位线（禁用/降级/改密）：
 *    若校验失败或已被吊销，公开路径降级为匿名放行（避免过期 token 阻断公开页面），受保护路径返回 401；
 * 4. 对 /api/admin/** 额外要求 ADMIN 角色，最后重新写入可信身份头透传给下游。</p>
 */
@Slf4j
@Component
public class JwtAuthFilter implements GlobalFilter, Ordered {

    private final JwtProperties jwtProperties;
    private final ReactiveStringRedisTemplate redisTemplate;

    public JwtAuthFilter(JwtProperties jwtProperties) {
        this(jwtProperties, null);
    }

    @Autowired
    public JwtAuthFilter(JwtProperties jwtProperties, ReactiveStringRedisTemplate redisTemplate) {
        this.jwtProperties = jwtProperties;
        this.redisTemplate = redisTemplate;
    }

    /**
     * 校验 token 并向下游注入用户身份头。
     */
    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getURI().getPath();
        String method = request.getMethod() == null ? "GET" : request.getMethod().name();
        String auth = request.getHeaders().getFirst("Authorization");
        boolean publicPath = isPublic(path, method);

        // 入口无条件剥离客户端自带身份头，杜绝公开路径或异常分支透传伪造的 X-User-Id
        ServerWebExchange anonymousExchange = stripIdentityHeaders(exchange);

        // 公开路径不要求登录；受保护路径缺少 Bearer token 时直接返回 401
        if (auth == null || !auth.startsWith("Bearer ")) {
            if (publicPath) {
                return chain.filter(anonymousExchange);
            }
            return write(exchange, HttpStatus.UNAUTHORIZED, 401, "未登录或 token 缺失");
        }

        Claims claims;
        try {
            claims = JwtUtils.parseToken(jwtProperties.getSecret(), auth.substring(7));
        } catch (Exception e) {
            log.warn("JWT 校验失败：{}", e.getMessage());
            if (publicPath) {
                return chain.filter(anonymousExchange);
            }
            return write(exchange, HttpStatus.UNAUTHORIZED, 401, "登录状态已失效");
        }

        String userId = claims.getSubject();
        long issuedAtMs = extractIssuedAtMillis(claims);
        return isTokenRevoked(userId, issuedAtMs)
                .flatMap(revoked -> {
                    if (revoked) {
                        if (publicPath) {
                            return chain.filter(anonymousExchange);
                        }
                        return write(exchange, HttpStatus.UNAUTHORIZED, 401, "登录状态已失效");
                    }
                    String role = claims.get("role", String.class);
                    // 管理端路径统一前缀 /api/admin/，非 ADMIN 角色直接拒绝
                    if (path.startsWith("/api/admin/") && !"ADMIN".equalsIgnoreCase(role)) {
                        return write(exchange, HttpStatus.FORBIDDEN, 403, "无管理员权限");
                    }
                    ServerHttpRequest mutated = request.mutate()
                            .headers(headers -> {
                                headers.remove("X-User-Id");
                                headers.remove("X-Username");
                                headers.remove("X-User-Role");
                                headers.set("X-User-Id", userId);
                                headers.set("X-Username", claims.get("username", String.class));
                                headers.set("X-User-Role", role);
                            })
                            .build();
                    return chain.filter(exchange.mutate().request(mutated).build());
                });
    }

    private ServerWebExchange stripIdentityHeaders(ServerWebExchange exchange) {
        ServerHttpRequest stripped = exchange.getRequest().mutate()
                .headers(headers -> {
                    headers.remove("X-User-Id");
                    headers.remove("X-Username");
                    headers.remove("X-User-Role");
                })
                .build();
        return exchange.mutate().request(stripped).build();
    }

    private long extractIssuedAtMillis(Claims claims) {
        Number iatMs = claims.get("iatMs", Number.class);
        if (iatMs != null) {
            return iatMs.longValue();
        }
        Date issuedAt = claims.getIssuedAt();
        // 标准 JWT iat 精确到秒，向上补足 999ms 避免兼容旧 token 时误杀同秒请求
        return issuedAt == null ? 0L : issuedAt.getTime() + 999L;
    }

    /**
     * 检查用户 token 是否早于账号禁用、角色变更或密码修改的水位线时间戳；Redis 故障时按 fail-open 放行。
     */
    private Mono<Boolean> isTokenRevoked(String userId, long issuedAtMs) {
        if (redisTemplate == null || !StringUtils.hasText(userId)) {
            return Mono.just(false);
        }
        String key = JwtUtils.INVALID_AFTER_KEY_PREFIX + userId;
        return redisTemplate.opsForValue().get(key)
                .map(val -> {
                    if (!StringUtils.hasText(val)) {
                        return false;
                    }
                    try {
                        long invalidAfterMs = Long.parseLong(val.trim());
                        return issuedAtMs < invalidAfterMs;
                    } catch (NumberFormatException e) {
                        return false;
                    }
                })
                .defaultIfEmpty(false)
                .onErrorResume(e -> {
                    log.warn("检查 JWT 吊销状态失败，降级放行，userId={}：{}", userId, e.getMessage());
                    return Mono.just(false);
                });
    }

    /**
     * 判断是否为无需登录的公开路径。
     *
     * <p>登录、注册、健康检查，以及商品详情、榜单等只读 GET 接口对外公开。</p>
     */
    private boolean isPublic(String path, String method) {
        if (path.equals("/api/auth/login") || path.equals("/api/auth/register")) {
            return true;
        }
        if (path.startsWith("/actuator/health")) {
            return true;
        }
        if ("GET".equals(method) && (path.startsWith("/api/products/") || path.equals("/api/seckill/list"))) {
            return true;
        }
        return "GET".equals(method) && path.startsWith("/api/boards/");
    }

    /**
     * 直接向响应写入统一格式的 JSON 错误体（字段与 R 对齐）。
     */
    private Mono<Void> write(ServerWebExchange exchange, HttpStatus status, int code, String msg) {
        exchange.getResponse().setStatusCode(status);
        exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
        String body = "{\"code\":" + code + ",\"msg\":\"" + msg + "\",\"data\":null}";
        DataBuffer buffer = exchange.getResponse().bufferFactory()
                .wrap(body.getBytes(StandardCharsets.UTF_8));
        return exchange.getResponse().writeWith(Mono.just(buffer));
    }

    /**
     * 过滤器顺序：-200，在边缘防洪（-300）之后、身份优先主体限流（-100）之前执行，
     * 便于主体限流按可信 X-User-Id 计费，避免公司 NAT 同出口 IP 互相误伤。
     */
    @Override
    public int getOrder() {
        return -200;
    }
}
