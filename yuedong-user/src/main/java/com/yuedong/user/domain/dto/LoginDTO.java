/**
 * 文件说明：登录请求参数（dto 层）。
 * 职责：接收 POST /auth/login 的请求体，配合 @Valid 做非空校验。
 * 被谁调用：AuthController.login，校验后传给 UserService.login。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.user.domain.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/**
 * 登录请求参数。
 * 字段：username 用户名；password 明文密码（仅用于本次校验，不做持久化）。
 */
@Data
public class LoginDTO {
    @NotBlank(message = "用户名不能为空")
    private String username;
    @NotBlank(message = "密码不能为空")
    private String password;
}
