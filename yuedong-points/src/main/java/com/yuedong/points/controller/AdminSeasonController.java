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
 * 鉴权：网关对 {@code /api/admin/**} 强制校验 JWT 中的 {@code role=ADMIN}，非管理员直接 403，
 * 因此本层不再重复做角色判断；实现上仍应只在管理端网关路由下暴露。
 */
@RestController
@RequestMapping("/admin/seasons")
@RequiredArgsConstructor
public class AdminSeasonController {

    private final SeasonService seasonService;

    @GetMapping
    public R<List<Season>> list() {
        return R.ok(seasonService.listAll());
    }

    @PostMapping
    public R<Void> create(@Valid @RequestBody SeasonFormDTO dto) {
        seasonService.createSeason(dto);
        return R.ok();
    }

    @PutMapping("/{id}/close")
    public R<Void> close(@PathVariable("id") Integer id) {
        seasonService.closeSeason(id);
        return R.ok();
    }
}
