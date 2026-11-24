/**
 * 文件说明：管理端用户分页查询参数（dto 层）。
 * 职责：承载 GET /admin/users/page 的过滤条件。
 * 被谁调用：AdminUserController.page，传入 UserService.pageAdminUsers。
 * 依赖：PageQuery（分页基类）。
 */
package com.yuedong.user.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 管理端用户分页查询参数。
 * 字段：keyword 同时模糊匹配用户名与昵称；role 角色（USER/ADMIN）；status 状态（0 禁用、1 启用）。
 * 所有过滤字段可空，为空时不参与过滤。
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class AdminUserPageQuery extends PageQuery {
    private String keyword;
    private String role;
    private Integer status;
}
