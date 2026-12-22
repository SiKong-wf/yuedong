/*
 * 文件说明：全局异常处理器 GlobalExceptionHandler。
 * 所属层：yuedong-common 统一异常处理，随各服务的组件扫描生效。
 * 被调用方：Spring MVC 在 Controller 抛出异常时回调。
 * 依赖：R、ErrorCode、Spring Web 异常类型。
 */
package com.yuedong.common.exception;

import com.yuedong.common.domain.R;
import lombok.extern.slf4j.Slf4j;
import org.springframework.validation.FieldError;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.multipart.MaxUploadSizeExceededException;

/**
 * 将 Controller 异常转为统一返回体 R；HTTP 状态码保持 200，前端须按 {@code code} 判断成败。
 */
@Slf4j
@RestControllerAdvice
public class GlobalExceptionHandler {

    @ExceptionHandler(BizException.class)
    public R<Void> handleBiz(BizException e) {
        return R.error(e.getCode(), e.getMessage());
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    public R<Void> handleValid(MethodArgumentNotValidException e) {
        FieldError fieldError = e.getBindingResult().getFieldError();
        String message = fieldError == null ? "参数校验失败" : fieldError.getDefaultMessage();
        return R.error(ErrorCode.BAD_REQUEST, message);
    }

    @ExceptionHandler(IllegalArgumentException.class)
    public R<Void> handleIllegalArgument(IllegalArgumentException e) {
        return R.error(ErrorCode.BAD_REQUEST, e.getMessage());
    }

    /** 上传超限按 400 处理，避免误报 500。 */
    @ExceptionHandler(MaxUploadSizeExceededException.class)
    public R<Void> handleMaxUploadSize(MaxUploadSizeExceededException e) {
        return R.error(ErrorCode.BAD_REQUEST, "上传文件过大");
    }

    /** 兜底未知异常：仅服务端记录堆栈，对外返回通用 500 提示。 */
    @ExceptionHandler(Exception.class)
    public R<Void> handleException(Exception e) {
        log.error("请求处理失败", e);
        return R.error(ErrorCode.SERVER_ERROR, "服务内部错误");
    }
}
