/**
 * 文件说明：管理端修改用户角色请求参数（dto 层）。
 * 职责：接收 PUT /admin/users/{id}/role 的请求体。
 * 被谁调用：AdminUserController.updateRole，校验后传给 UserService.updateRole。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.user.domain.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

/**
 * 用户角色请求参数。
 * 字段：role 仅允许 USER 或 ADMIN。
 */
@Data
public class UpdateRoleDTO {
    @NotBlank(message = "角色不能为空")
    private String role;
}
