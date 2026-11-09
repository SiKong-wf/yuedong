/**
 * 文件说明：运动记录用户端接口（controller 层）。
 * 职责：运动类型/规则查询、运动记录提交、本人记录分页、详情与删除。
 * 被谁调用：前端经网关 /api/sport/** 访问（StripPrefix=1 后到达本类）。
 * 依赖：SportService。
 * 鉴权说明：GET /sport/types、GET /sport/rules 在网关白名单内可匿名访问，
 * 其余接口需登录，用户身份由网关解析 JWT 后经 X-User-Id 透传。
 */
package com.yuedong.sport.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.SportRecordFormDTO;
import com.yuedong.sport.domain.dto.SportRecordPageQuery;
import com.yuedong.sport.domain.entity.SportType;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.service.SportService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 运动记录用户端控制器。
 * 路径前缀 /sport；除类型与规则查询外均要求登录，数据按当前用户隔离。
 */
@RestController
@RequestMapping("/sport")
@RequiredArgsConstructor
public class SportController {

    private final SportService sportService;

    /**
     * 查询启用的运动类型（按 sort 升序）。
     * HTTP：GET /sport/types，匿名可访问。
     */
    @GetMapping("/types")
    public R<List<SportType>> types() {
        return R.ok(sportService.listTypes());
    }

    /**
     * 查询全部启用/停用的积分规则，供前端展示计分方式。
     * HTTP：GET /sport/rules，匿名可访问。
     */
    @GetMapping("/rules")
    public R<List<com.yuedong.sport.domain.entity.SportPointsRule>> rules() {
        return R.ok(sportService.listRules());
    }

    /**
     * 提交运动记录。
     * HTTP：POST /sport/records，需登录；返回新记录 id。
     * 幂等：clientRecordNo 在同一用户下唯一，重复提交返回 40001。
     */
    @PostMapping("/records")
    public R<Long> createRecord(@Valid @RequestBody SportRecordFormDTO dto) {
        return R.ok(sportService.createRecord(dto));
    }

    /**
     * 分页查询当前用户的运动记录。
     * HTTP：GET /sport/records/page，需登录；按开始时间倒序。
     */
    @GetMapping("/records/page")
    public R<PageDTO<SportRecordVO>> pageMyRecords(SportRecordPageQuery query) {
        return R.ok(sportService.pageMyRecords(query));
    }

    /**
     * 查询本人某条运动记录详情。
     * HTTP：GET /sport/records/{id}，需登录；非本人记录按不存在处理。
     */
    @GetMapping("/records/{id}")
    public R<SportRecordVO> detail(@PathVariable("id") Long id) {
        return R.ok(sportService.detail(id));
    }

    /**
     * 删除（申诉）本人运动记录。
     * HTTP：DELETE /sport/records/{id}，需登录；实际是置为“审核中”，等待管理员审核。
     */
    @DeleteMapping("/records/{id}")
    public R<Void> delete(@PathVariable("id") Long id) {
        sportService.deleteMyRecord(id);
        return R.ok();
    }
}
