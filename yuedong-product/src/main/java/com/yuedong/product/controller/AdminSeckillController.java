/*
 * 职责：管理端秒杀活动接口，提供活动列表、创建、发布预热与下线。
 * 所属层：controller
 * 被谁调用：yuedong-web 管理后台经网关 /api/admin/seckill/** 转发（需 ADMIN 权限）
 * 依赖：SeckillService
 */
package com.yuedong.product.controller;

import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.SeckillFormDTO;
import com.yuedong.product.domain.vo.SeckillProductVO;
import com.yuedong.product.service.SeckillService;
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
 * 管理端秒杀活动接口。
 */
@RestController
@RequestMapping("/admin/seckill")
@RequiredArgsConstructor
public class AdminSeckillController {

    private final SeckillService seckillService;

    @GetMapping("/list")
    public R<List<SeckillProductVO>> list() {
        return R.ok(seckillService.listAdmin());
    }

    @PostMapping
    public R<String> create(@Valid @RequestBody SeckillFormDTO dto) {
        return R.ok(String.valueOf(seckillService.create(dto)));
    }

    @PutMapping("/{id}/publish")
    public R<Void> publish(@PathVariable("id") Long id) {
        seckillService.publish(id);
        return R.ok();
    }

    @PutMapping("/{id}/reheat")
    public R<Void> reheat(@PathVariable("id") Long id) {
        seckillService.reheat(id);
        return R.ok();
    }

    @PutMapping("/{id}/offline")
    public R<Void> offline(@PathVariable("id") Long id) {
        seckillService.offline(id);
        return R.ok();
    }
}
