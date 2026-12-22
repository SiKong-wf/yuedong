/**
 * 文件说明：修改个人资料请求参数（dto 层）。
 * 职责：接收 PATCH /user/me 的请求体，承载昵称。
 * 被谁调用：UserController.updateProfile，校验后传给 UserService.updateProfile。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.user.domain.dto;

import jakarta.validation.constraints.Size;
import lombok.Data;

/** nickname 不能为空白，由服务端去首尾空白后校验。 */
@Data
public class UpdateProfileDTO {
    @Size(max = 30, message = "昵称不能超过30个字符")
    private String nickname;
}
