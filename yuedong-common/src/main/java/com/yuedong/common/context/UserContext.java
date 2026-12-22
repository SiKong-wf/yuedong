/*
 * 文件说明：当前登录用户上下文 UserContext。
 * 所属层：yuedong-common 请求上下文工具。
 * 被调用方：各服务 Controller/Service 读取当前用户；UserContextFilter 负责写入与清理。
 * 依赖：ThreadLocal。
 */
package com.yuedong.common.context;

/**
 * 基于 {@link ThreadLocal} 保存当前线程用户信息（未登录时各 getter 返回 {@code null}）。
 *
 * <p>由 {@link UserContextFilter} 写入，请求结束时必须调用 {@link #clear()}，
 * 防止线程池复用导致用户信息串号或内存泄漏。</p>
 */
public final class UserContext {
    private static final ThreadLocal<Long> USER_ID = new ThreadLocal<>();
    private static final ThreadLocal<String> USERNAME = new ThreadLocal<>();
    private static final ThreadLocal<String> ROLE = new ThreadLocal<>();

    private UserContext() {
    }

    public static void set(Long userId, String username, String role) {
        USER_ID.set(userId);
        USERNAME.set(username);
        ROLE.set(role);
    }

    public static Long getUserId() {
        return USER_ID.get();
    }

    public static String getUsername() {
        return USERNAME.get();
    }

    public static String getRole() {
        return ROLE.get();
    }

    public static boolean isAdmin() {
        return "ADMIN".equalsIgnoreCase(ROLE.get());
    }

    public static void clear() {
        USER_ID.remove();
        USERNAME.remove();
        ROLE.remove();
    }
}
