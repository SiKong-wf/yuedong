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

@Slf4j
@Component
@RequiredArgsConstructor
public class JwtAuthFilter implements GlobalFilter, Ordered {

    private final JwtProperties jwtProperties;

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getURI().getPath();
        String method = request.getMethod().name();
        String auth = request.getHeaders().getFirst("Authorization");
        boolean publicPath = isPublic(path, method);

        if (auth == null || !auth.startsWith("Bearer ")) {
            if (publicPath) {
                return chain.filter(exchange);
            }
            return write(exchange, HttpStatus.UNAUTHORIZED, 401, "未登录或 token 缺失");
        }

        try {
            Claims claims = JwtUtils.parseToken(jwtProperties.getSecret(), auth.substring(7));
            String role = claims.get("role", String.class);
            if (path.startsWith("/api/admin/") && !"ADMIN".equalsIgnoreCase(role)) {
                return write(exchange, HttpStatus.FORBIDDEN, 403, "无管理员权限");
            }
            ServerHttpRequest mutated = request.mutate()
                    .headers(headers -> {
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

    private Mono<Void> write(ServerWebExchange exchange, HttpStatus status, int code, String msg) {
        exchange.getResponse().setStatusCode(status);
        exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
        String body = "{\"code\":" + code + ",\"msg\":\"" + msg + "\",\"data\":null}";
        DataBuffer buffer = exchange.getResponse().bufferFactory()
                .wrap(body.getBytes(StandardCharsets.UTF_8));
        return exchange.getResponse().writeWith(Mono.just(buffer));
    }

    @Override
    public int getOrder() {
        return -100;
    }
}
