/**
 * 文件说明：注册请求参数（dto 层）。
 * 职责：接收 POST /auth/register 的请求体并做长度/非空校验。
 * 被谁调用：AuthController.register，校验后传给 UserService.register。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.user.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 注册请求参数。
 * 字段：username 用户名（3~30 字符）；password 明文密码（6~30 字符，落库前由服务端 BCrypt 加密）；
 * nickname 昵称（可空，最长 30，缺省时回退为用户名）。
 */
@Data
public class RegisterDTO {
    @NotBlank(message = "用户名不能为空")
    @Size(min = 3, max = 30, message = "用户名长度需在3~30之间")
    private String username;
    @NotBlank(message = "密码不能为空")
    @Size(min = 6, max = 30, message = "密码长度需在6~30之间")
    private String password;
    @Size(max = 30, message = "昵称过长")
    private String nickname;
}
