/*
 * 文件说明：业务异常 BizException。
 * 所属层：yuedong-common 异常体系。
 * 被调用方：各服务 Service/Controller 抛出，由 GlobalExceptionHandler 统一转换。
 * 依赖：ErrorCode（默认错误码）。
 */
package com.yuedong.common.exception;

import lombok.Getter;

/**
 * 可预期的业务失败异常，由 {@link GlobalExceptionHandler} 转为统一返回体 R 且不打印堆栈。
 */
@Getter
public class BizException extends RuntimeException {
    private final int code;

    public BizException(int code, String message) {
        super(message);
        this.code = code;
    }

    public BizException(String message) {
        this(ErrorCode.BAD_REQUEST, message);
    }
}
