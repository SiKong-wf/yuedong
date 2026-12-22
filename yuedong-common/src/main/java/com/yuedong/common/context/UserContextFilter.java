/*
 * 文件说明：用户上下文过滤器 UserContextFilter。
 * 所属层：yuedong-common Web 过滤器，由各 Servlet 服务的组件扫描注册。
 * 被调用方：Spring MVC 请求链，在 Controller 之前执行。
 * 依赖：UserContext。
 */
package com.yuedong.common.context;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;

/**
 * 读取网关注入的 {@code X-User-Id / X-Username / X-User-Role} 写入 {@link UserContext}，
 * 并在请求结束后清理。业务服务端口不应直接对外暴露，防止客户端伪造这些请求头。
 */
@Component
public class UserContextFilter extends OncePerRequestFilter {

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response,
                                    FilterChain filterChain) throws ServletException, IOException {
        try {
            String userId = request.getHeader("X-User-Id");
            // 网关校验 JWT 后注入 X-User-Id；缺失时按匿名请求处理，不写入上下文
            if (userId != null && !userId.isBlank()) {
                UserContext.set(Long.valueOf(userId),
                        request.getHeader("X-Username"),
                        request.getHeader("X-User-Role"));
            }
            filterChain.doFilter(request, response);
        } finally {
            // 线程池会复用线程，必须清理避免用户信息泄漏到后续请求
            UserContext.clear();
        }
    }
}
