/*
 * 文件说明：全局错误码常量。
 * 所属层：yuedong-common 异常体系。
 * 被调用方：BizException 构造、GlobalExceptionHandler、各服务业务校验。
 * 依赖：无。
 */
package com.yuedong.common.exception;

/**
 * 2xx/4xx/5xx 段复用 HTTP 语义；4xxxx 为业务错误码（前三位对齐 HTTP 语义，如 404xx 资源不存在、42900 限流）。
 */
public final class ErrorCode {
    public static final int SUCCESS = 200;
    public static final int BAD_REQUEST = 400;
    public static final int UNAUTHORIZED = 401;
    public static final int FORBIDDEN = 403;
    public static final int NOT_FOUND = 404;
    public static final int CONFLICT = 409;
    public static final int SERVER_ERROR = 500;

    public static final int SPORT_RECORD_DUPLICATE = 40001;
    public static final int SPORT_DATA_INVALID = 40002;
    public static final int DAILY_POINTS_LIMIT = 40003;
    public static final int RECORD_STATUS_INVALID = 40004;
    public static final int SIGN_DUPLICATE = 40005;

    public static final int USER_NOT_FOUND = 40401;
    public static final int SEASON_NOT_FOUND = 40402;
    public static final int PRODUCT_NOT_FOUND = 40403;
    public static final int COUPON_NOT_FOUND = 40404;

    public static final int SERVER_BUSY = 42900;

    private ErrorCode() {
    }
}
