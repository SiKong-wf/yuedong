/**
 * 文件说明：运动管理端接口（controller 层）。
 * 职责：积分规则维护、全量运动记录分页查询、记录审核。
 * 被谁调用：管理端前端经网关 /api/admin/** 访问（StripPrefix=1 后到达本类）。
 * 依赖：SportService。
 * 鉴权说明：/api/admin/** 由网关 JwtAuthFilter 校验 ADMIN 角色，本类不再重复鉴权。
 */
package com.yuedong.sport.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.AdminRecordPageQuery;
import com.yuedong.sport.domain.dto.AuditFormDTO;
import com.yuedong.sport.domain.dto.RuleFormDTO;
import com.yuedong.sport.domain.entity.SportPointsRule;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.service.SportService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 运动管理端控制器。
 * 路径前缀 /admin，所有接口都要求管理员身份（由网关保证）；
 * 返回体统一为 R&lt;T&gt;。
 */
@RestController
@RequestMapping("/admin")
@RequiredArgsConstructor
public class AdminSportController {

    private final SportService sportService;

    /**
     * 查询全部积分规则（含停用）。
     * HTTP：GET /admin/sport/rules，需管理员 token。
     */
    @GetMapping("/sport/rules")
    public R<List<SportPointsRule>> rules() {
        return R.ok(sportService.listRules());
    }

    /**
     * 新增积分规则。
     * HTTP：POST /admin/sport/rules，需管理员 token；同一运动类型只能有一条规则（唯一索引）。
     */
    @PostMapping("/sport/rules")
    public R<Void> saveRule(@Valid @RequestBody RuleFormDTO dto) {
        sportService.saveRule(dto);
        return R.ok();
    }

    /**
     * 修改积分规则。
     * HTTP：PUT /admin/sport/rules/{id}，需管理员 token；规则不存在返回 404。
     */
    @PutMapping("/sport/rules/{id}")
    public R<Void> updateRule(@PathVariable("id") Long id,
                              @Valid @RequestBody RuleFormDTO dto) {
        sportService.updateRule(id, dto);
        return R.ok();
    }

    /**
     * 分页查询全部用户的运动记录。
     * HTTP：GET /admin/records/page，需管理员 token；支持按用户、状态、类型、时间范围过滤。
     */
    @GetMapping("/records/page")
    public R<PageDTO<SportRecordVO>> pageRecords(AdminRecordPageQuery query) {
        return R.ok(sportService.pageAdminRecords(query));
    }

    /**
     * 审核运动记录。
     * HTTP：PUT /admin/records/{id}/audit，需管理员 token。
     * 请求体 action：1 通过（状态恢复为已计分）、2 判定无效（状态置为已失效并通知积分服务扣回）。
     */
    @PutMapping("/records/{id}/audit")
    public R<Void> audit(@PathVariable("id") Long id,
                         @Valid @RequestBody AuditFormDTO dto) {
        sportService.audit(id, dto);
        return R.ok();
    }
}
