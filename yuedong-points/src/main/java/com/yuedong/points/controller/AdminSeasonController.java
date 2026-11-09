/*
 * 后台赛季管理接口。
 * 职责：赛季列表、新建赛季、结束赛季。
 * 所属层：controller（admin）。
 * 被谁调用：网关 yuedong-gateway（/api/admin/seasons/** 去掉前缀后转发），后台管理端赛季配置页。
 * 依赖：SeasonService。
 */
package com.yuedong.points.controller;

import com.yuedong.common.domain.R;
import com.yuedong.points.domain.dto.SeasonFormDTO;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.service.SeasonService;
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
 * 赛季管理控制器，统一前缀 {@code /admin/seasons}（对外为 {@code /api/admin/seasons}）。
 *
 * <p>鉴权：网关对 {@code /api/admin/**} 强制校验 JWT 中的 {@code role=ADMIN}，非管理员直接 403，
 * 因此本层不再重复做角色判断；实现上仍应只在管理端网关路由下暴露。
 */
@RestController
@RequestMapping("/admin/seasons")
@RequiredArgsConstructor
public class AdminSeasonController {

    private final SeasonService seasonService;

    /**
     * GET /admin/seasons：查询全部赛季（含已结束）。
     *
     * @return {@code R<List<Season>>}，直接返回实体（含创建/更新时间）
     */
    @GetMapping
    public R<List<Season>> list() {
        return R.ok(seasonService.listAll());
    }

    /**
     * POST /admin/seasons：新建赛季，名称唯一。
     *
     * @param dto 名称与起止日期，由 {@code @Valid} 做非空校验
     * @return {@code R<Void>}，校验失败或名称重复时抛出对应业务异常
     */
    @PostMapping
    public R<Void> create(@Valid @RequestBody SeasonFormDTO dto) {
        seasonService.createSeason(dto);
        return R.ok();
    }

    /**
     * PUT /admin/seasons/{id}/close：结束赛季（状态置为 2）。
     *
     * @return {@code R<Void>}
     */
    @PutMapping("/{id}/close")
    public R<Void> close(@PathVariable("id") Integer id) {
        seasonService.closeSeason(id);
        return R.ok();
    }
}
