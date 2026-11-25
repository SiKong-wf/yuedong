/**
 * 文件说明：运动管理端接口（controller 层）。
 * 职责：全量运动记录分页查询（只读）。
 * 被谁调用：管理端前端经网关 /api/admin/** 访问（StripPrefix=1 后到达本类）。
 * 依赖：SportService。
 * 鉴权说明：/api/admin/** 由网关 JwtAuthFilter 校验 ADMIN 角色，本类不再重复鉴权。
 */
package com.yuedong.sport.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.AdminRecordPageQuery;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.service.SportService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 运动管理端控制器。
 * 路径前缀 /admin，所有接口都要求管理员身份（由网关保证）。
 */
@RestController
@RequestMapping("/admin")
@RequiredArgsConstructor
public class AdminSportController {

    private final SportService sportService;

    /**
     * 分页查询全部用户的运动记录。
     * HTTP：GET /admin/records/page，需管理员 token；支持按用户、我的运动、时间范围过滤。
     */
    @GetMapping("/records/page")
    public R<PageDTO<SportRecordVO>> pageRecords(AdminRecordPageQuery query) {
        return R.ok(sportService.pageAdminRecords(query));
    }
}
