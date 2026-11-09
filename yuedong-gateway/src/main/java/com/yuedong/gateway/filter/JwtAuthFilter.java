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
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;

/**
 * 全局 JWT 认证过滤器。
 *
 * <p>处理流程：公开路径直接放行；其余请求要求 Authorization: Bearer token；
 * 校验签名与有效期后，对 /api/admin/** 额外要求 ADMIN 角色；
 * 最后删除客户端可能伪造的身份头，再用 token 内容重新写入 X-User-Id、X-Username、X-User-Role 供下游服务使用。
 * 执行顺序 -100，晚于限流过滤器（-200），早于路由转发。</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class JwtAuthFilter implements GlobalFilter, Ordered {

    private final JwtProperties jwtProperties;

    /**
     * 校验 token 并向下游注入用户身份头。
     */
    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getURI().getPath();
        String method = request.getMethod().name();
        String auth = request.getHeaders().getFirst("Authorization");
        boolean publicPath = isPublic(path, method);

        // 公开路径不要求登录；受保护路径缺少 Bearer token 时直接返回 401
        if (auth == null || !auth.startsWith("Bearer ")) {
            if (publicPath) {
                return chain.filter(exchange);
            }
            return write(exchange, HttpStatus.UNAUTHORIZED, 401, "未登录或 token 缺失");
        }

        try {
            Claims claims = JwtUtils.parseToken(jwtProperties.getSecret(), auth.substring(7));
            String role = claims.get("role", String.class);
            // 管理端路径统一前缀 /api/admin/，非 ADMIN 角色直接拒绝
            if (path.startsWith("/api/admin/") && !"ADMIN".equalsIgnoreCase(role)) {
                return write(exchange, HttpStatus.FORBIDDEN, 403, "无管理员权限");
            }
            ServerHttpRequest mutated = request.mutate()
                    .headers(headers -> {
                        // 伪造头清理：先移除客户端自带身份头，再以 JWT 内容覆盖，防止伪造越权
                        headers.remove("X-User-Id");
                        headers.remove("X-Username");
                        headers.remove("X-User-Role");
                        headers.set("X-User-Id", claims.getSubject());
                        headers.set("X-Username", claims.get("username", String.class));
                        headers.set("X-User-Role", role);
                    })
                    .build();
            return chain.filter(exchange.mutate().request(mutated).build());
        } catch (Exception e) {
            log.warn("JWT 校验失败：{}", e.getMessage());
            return write(exchange, HttpStatus.UNAUTHORIZED, 401, "登录状态已失效");
        }
    }

    /**
     * 判断是否为无需登录的公开路径。
     *
     * <p>登录、注册、健康检查，以及运动类型/规则、商品详情、榜单等只读 GET 接口对外公开。</p>
     */
    private boolean isPublic(String path, String method) {
        if (path.equals("/api/auth/login") || path.equals("/api/auth/register")) {
            return true;
        }
        if (path.startsWith("/actuator/health")) {
            return true;
        }
        if ("GET".equals(method) && (path.equals("/api/sport/types")
                || path.equals("/api/sport/rules") || path.startsWith("/api/products/"))) {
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
     * 过滤器顺序：-100，在限流（-200）之后、路由转发之前执行。
     */
    @Override
    public int getOrder() {
        return -100;
    }
}
