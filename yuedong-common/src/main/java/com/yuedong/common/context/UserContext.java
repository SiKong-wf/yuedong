/*
 * 文件说明：当前登录用户上下文 UserContext。
 * 所属层：yuedong-common 请求上下文工具。
 * 被调用方：各服务 Controller/Service 读取当前用户；UserContextFilter 负责写入与清理。
 * 依赖：ThreadLocal。
 */
package com.yuedong.common.context;

/**
 * 基于 ThreadLocal 的当前请求用户上下文。
 *
 * <p>由 UserContextFilter 在请求进入时从网关注入的请求头写入，请求结束时必须调用 {@link #clear()}。
 * ThreadLocal 仅在当前线程有效，而 Tomcat 线程池会复用线程，未清理会导致用户信息串号或内存泄漏。</p>
 */
public final class UserContext {
    private static final ThreadLocal<Long> USER_ID = new ThreadLocal<>();
    private static final ThreadLocal<String> USERNAME = new ThreadLocal<>();
    private static final ThreadLocal<String> ROLE = new ThreadLocal<>();

    private UserContext() {
    }

    /**
     * 写入当前请求的用户信息。
     */
    public static void set(Long userId, String username, String role) {
        USER_ID.set(userId);
        USERNAME.set(username);
        ROLE.set(role);
    }

    /**
     * 获取当前用户 ID，未登录时为 null。
     */
    public static Long getUserId() {
        return USER_ID.get();
    }

    /**
     * 获取当前用户名，未登录时为 null。
     */
    public static String getUsername() {
        return USERNAME.get();
    }

    /**
     * 获取当前用户角色，未登录时为 null。
     */
    public static String getRole() {
        return ROLE.get();
    }

    /**
     * 判断当前用户是否管理员（角色忽略大小写比较）。
     */
    public static boolean isAdmin() {
        return "ADMIN".equalsIgnoreCase(ROLE.get());
    }

    /**
     * 清理当前线程的用户信息，必须在请求结束时调用。
     */
    public static void clear() {
        USER_ID.remove();
        USERNAME.remove();
        ROLE.remove();
    }
}
