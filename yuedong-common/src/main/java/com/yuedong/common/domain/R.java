/*
 * 文件说明：统一返回体 R<T>。
 * 所属层：yuedong-common 公共返回体，供所有业务服务与网关共享。
 * 被调用方：各服务 Controller 返回结果、GlobalExceptionHandler 组装错误响应。
 * 依赖：Lombok 生成访问器，无业务依赖。
 */
package com.yuedong.common.domain;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 约定 {@code code=200} 表示成功，其余错误码见 {@code ErrorCode}；
 * 网关（{@code JwtAuthFilter}、{@code TokenBucketLimiter}）直写 JSON 错误响应时也保持同一字段结构。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class R<T> {
    private int code;
    private String msg;
    private T data;

    public static <T> R<T> ok(T data) {
        return new R<>(200, "OK", data);
    }

    public static R<Void> ok() {
        return new R<>(200, "OK", null);
    }

    public static <T> R<T> error(int code, String msg) {
        return new R<>(code, msg, null);
    }

    public boolean success() {
        return code == 200;
    }
}
