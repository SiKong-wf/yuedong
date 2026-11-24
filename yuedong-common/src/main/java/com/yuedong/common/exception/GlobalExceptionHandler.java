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
 * 全局异常处理。
 *
 * <p>通过 @RestControllerAdvice 拦截 Controller 抛出的异常并转换为统一返回体 R。
 * 注意：这里只设置响应体，HTTP 状态码仍为 200，前端需按 code 判断成败。
 * 未覆盖的异常统一转为 500，并记录完整堆栈。</p>
 */
@Slf4j
@RestControllerAdvice
public class GlobalExceptionHandler {

    /**
     * 处理业务异常，保留原始错误码与提示。
     */
    @ExceptionHandler(BizException.class)
    public R<Void> handleBiz(BizException e) {
        return R.error(e.getCode(), e.getMessage());
    }

    /**
     * 处理 @Valid 参数校验失败，取第一条字段错误信息返回 400。
     */
    @ExceptionHandler(MethodArgumentNotValidException.class)
    public R<Void> handleValid(MethodArgumentNotValidException e) {
        FieldError fieldError = e.getBindingResult().getFieldError();
        String message = fieldError == null ? "参数校验失败" : fieldError.getDefaultMessage();
        return R.error(ErrorCode.BAD_REQUEST, message);
    }

    /**
     * 处理非法参数异常，统一转为 400。
     */
    @ExceptionHandler(IllegalArgumentException.class)
    public R<Void> handleIllegalArgument(IllegalArgumentException e) {
        return R.error(ErrorCode.BAD_REQUEST, e.getMessage());
    }

    /**
     * 处理上传文件超过容器限制，返回 400 而不是 500。
     */
    @ExceptionHandler(MaxUploadSizeExceededException.class)
    public R<Void> handleMaxUploadSize(MaxUploadSizeExceededException e) {
        return R.error(ErrorCode.BAD_REQUEST, "上传文件过大");
    }

    /**
     * 兜底处理未知异常，记录日志并返回 500，避免堆栈信息泄露给前端。
     */
    @ExceptionHandler(Exception.class)
    public R<Void> handleException(Exception e) {
        log.error("请求处理失败", e);
        return R.error(ErrorCode.SERVER_ERROR, "服务内部错误");
    }
}
