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
 * 签到控制器，统一前缀 {@code /sign-records}（对外为 {@code /api/sign-records}）。
 *
 * <p>鉴权：两个接口都需登录，用户身份由网关注入的 {@code X-User-Id} 提供；
 * 重复签到不返回 5xx，而是由 SignService 抛 {@code SIGN_DUPLICATE} 业务异常，前端据此提示。
 */
@RestController
@RequestMapping("/sign-records")
@RequiredArgsConstructor
public class SignController {

    private final SignService signService;

    /**
     * POST /sign-records：执行今日签到。
     *
     * @return {@code R<SignResultVO>}，含连续天数、基础分、奖励分与合计分
     */
    @PostMapping
    public R<SignResultVO> sign() {
        return R.ok(signService.sign());
    }

    /**
     * GET /sign-records?month=yyyy-MM：查询指定月份签到日历，month 缺省为当前月。
     *
     * @return {@code R<SignRecordVO>}，含已签到日期列表与连续签到天数
     */
    @GetMapping
    public R<SignRecordVO> query(@RequestParam(value = "month", required = false) String month) {
        return R.ok(signService.query(month));
    }
}
