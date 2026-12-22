/*
 * 每日签到接口。
 * 职责：提供签到（POST）与按月签到日历查询（GET）。
 * 所属层：controller。
 * 被谁调用：网关 yuedong-gateway（/api/sign-records/** 去掉前缀后转发），前端签到模块。
 * 依赖：SignService。
 */
package com.yuedong.points.controller;

import com.yuedong.common.domain.R;
import com.yuedong.points.domain.vo.SignRecordVO;
import com.yuedong.points.domain.vo.SignResultVO;
import com.yuedong.points.service.SignService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 鉴权：两个接口均需登录（用户身份来自网关注入的 {@code X-User-Id}）；
 * 重复签到由 SignService 抛 {@code SIGN_DUPLICATE} 业务异常，而非 5xx。
 */
@RestController
@RequestMapping("/sign-records")
@RequiredArgsConstructor
public class SignController {

    private final SignService signService;

    @PostMapping
    public R<SignResultVO> sign() {
        return R.ok(signService.sign());
    }

    @GetMapping
    public R<SignRecordVO> query(@RequestParam(value = "month", required = false) String month) {
        return R.ok(signService.query(month));
    }
}
