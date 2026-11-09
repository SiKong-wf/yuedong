/*
 * 文件说明：业务异常 BizException。
 * 所属层：yuedong-common 异常体系。
 * 被调用方：各服务 Service/Controller 抛出，由 GlobalExceptionHandler 统一转换。
 * 依赖：ErrorCode（默认错误码）。
 */
package com.yuedong.common.exception;

import lombok.Getter;

/**
 * 业务异常，携带错误码。
 *
 * <p>由 GlobalExceptionHandler 捕获后转换为统一返回体 R。
 * 属于可预期的业务失败，转换时不打印堆栈，避免日志噪音。</p>
 */
@Getter
public class BizException extends RuntimeException {
    private final int code;

    /**
     * 使用指定错误码和提示构造异常。
     */
    public BizException(int code, String message) {
        super(message);
        this.code = code;
    }

    /**
     * 使用默认错误码 400（ErrorCode.BAD_REQUEST）构造异常。
     */
    public BizException(String message) {
        this(ErrorCode.BAD_REQUEST, message);
    }
}
