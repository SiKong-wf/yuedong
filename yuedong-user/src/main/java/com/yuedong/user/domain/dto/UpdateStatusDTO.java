/**
 * 文件说明：管理端修改用户状态请求参数（dto 层）。
 * 职责：接收 PUT /admin/users/{id}/status 的请求体。
 * 被谁调用：AdminUserController.updateStatus，校验后传给 UserService.updateStatus。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.user.domain.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

/**
 * 用户状态请求参数。
 * 字段：status 0 禁用、1 启用。
 */
@Data
public class UpdateStatusDTO {
    @NotNull(message = "状态不能为空")
    @Min(value = 0, message = "状态值不合法")
    @Max(value = 1, message = "状态值不合法")
    private Integer status;
}
