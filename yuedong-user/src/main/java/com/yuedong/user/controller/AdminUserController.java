/**
 * 文件说明：管理端用户管理接口（controller 层）。
 * 职责：用户分页查询、启用/禁用用户、调整用户角色。
 * 被谁调用：管理端前端经网关 /api/admin/users/** 访问（StripPrefix=1 后到达本类）。
 * 依赖：UserService。
 * 鉴权说明：/api/admin/** 由网关 JwtAuthFilter 校验 ADMIN 角色，本类不再重复鉴权。
 */
package com.yuedong.user.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.user.domain.dto.AdminUserPageQuery;
import com.yuedong.user.domain.dto.UpdateRoleDTO;
import com.yuedong.user.domain.dto.UpdateStatusDTO;
import com.yuedong.user.domain.vo.AdminUserVO;
import com.yuedong.user.service.UserService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 管理端用户控制器。
 * 路径前缀 /admin/users，所有接口都要求管理员身份（由网关保证）。
 */
@RestController
@RequestMapping("/admin/users")
@RequiredArgsConstructor
public class AdminUserController {

    private final UserService userService;

    /**
     * 用户分页查询。
     * HTTP：GET /admin/users/page，支持 pageNo/pageSize/keyword/role/status，按注册时间倒序。
     */
    @GetMapping("/page")
    public R<PageDTO<AdminUserVO>> page(AdminUserPageQuery query) {
        return R.ok(userService.pageAdminUsers(query));
    }

    /**
     * 启用或禁用用户。
     * HTTP：PUT /admin/users/{id}/status，请求体 {status:0|1}；禁止管理员禁用自己。
     */
    @PutMapping("/{id}/status")
    public R<Void> updateStatus(@PathVariable("id") Long id,
                                @Valid @RequestBody UpdateStatusDTO dto) {
        userService.updateStatus(id, dto);
        return R.ok();
    }

    /**
     * 调整用户角色。
     * HTTP：PUT /admin/users/{id}/role，请求体 {role:"USER"|"ADMIN"}；禁止管理员把自己降级。
     */
    @PutMapping("/{id}/role")
    public R<Void> updateRole(@PathVariable("id") Long id,
                              @Valid @RequestBody UpdateRoleDTO dto) {
        userService.updateRole(id, dto);
        return R.ok();
    }
}
