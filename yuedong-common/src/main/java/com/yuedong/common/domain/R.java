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
 * 统一 API 响应体。
 *
 * <p>约定 code=200 表示成功，其余为错误码（见 ErrorCode）；msg 为提示信息，data 为业务数据。
 * 网关的 JwtAuthFilter、RateLimitFilter 手写 JSON 响应时也保持同样的字段结构。</p>
 *
 * @param <T> 业务数据类型
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class R<T> {
    private int code;
    private String msg;
    private T data;

    /**
     * 构造带业务数据的成功响应（200）。
     */
    public static <T> R<T> ok(T data) {
        return new R<>(200, "OK", data);
    }

    /**
     * 构造无业务数据的成功响应（200）。
     */
    public static R<Void> ok() {
        return new R<>(200, "OK", null);
    }

    /**
     * 构造错误响应。
     *
     * @param code 错误码，通常取自 ErrorCode
     * @param msg  错误提示
     */
    public static <T> R<T> error(int code, String msg) {
        return new R<>(code, msg, null);
    }

    /**
     * 判断响应是否成功（code 为 200）。
     */
    public boolean success() {
        return code == 200;
    }
}
