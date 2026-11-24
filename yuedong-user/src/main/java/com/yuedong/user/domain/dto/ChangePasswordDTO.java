/**
 * 文件说明：修改密码请求参数（dto 层）。
 * 职责：接收 POST /user/me/password 的请求体。
 * 被谁调用：UserController.changePassword，校验后传给 UserService.changePassword。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.user.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 修改密码请求参数。
 * 字段：oldPassword 旧密码（用于校验身份）；newPassword 新密码（6~30 字符，落库前 BCrypt 加密）。
 */
@Data
public class ChangePasswordDTO {
    @NotBlank(message = "旧密码不能为空")
    private String oldPassword;
    @NotBlank(message = "新密码不能为空")
    @Size(min = 6, max = 30, message = "密码长度需在6~30之间")
    private String newPassword;
}
