/*
 * 用户端积分查询接口。
 * 职责：暴露「今日积分汇总」「积分流水分页」「按运动记录批量查实发积分」三个只读接口。
 * 所属层：controller。
 * 被谁调用：网关 yuedong-gateway（/api/points/** 去掉前缀后转发），前端积分中心页面。
 * 依赖：PointsService、UserContext（网关注入的 X-User-Id）。
 */
package com.yuedong.points.controller;

import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.points.domain.dto.PointsPageQuery;
import com.yuedong.points.domain.vo.PointsRecordVO;
import com.yuedong.points.domain.vo.PointsTodayVO;
import com.yuedong.points.domain.vo.SportRecordPointsVO;
import com.yuedong.points.service.PointsService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 鉴权：仅从网关透传的 {@code X-User-Id} 上下文取当前用户，不接受请求参数传入 userId，
 * 避免越权查询他人积分；未登录由 {@link #requireUser()} 抛 401 业务异常。
 */
@RestController
@RequestMapping("/points")
@RequiredArgsConstructor
public class PointsController {

    private final PointsService pointsService;

    @GetMapping("/today")
    public R<PointsTodayVO> today() {
        return R.ok(pointsService.queryToday(requireUser()));
    }

    @GetMapping("/records/page")
    public R<PageDTO<PointsRecordVO>> page(PointsPageQuery query) {
        return R.ok(pointsService.queryPage(requireUser(), query));
    }

    @GetMapping("/records/sport-points")
    public R<List<SportRecordPointsVO>> sportPoints(@RequestParam("recordIds") List<Long> recordIds) {
        return R.ok(pointsService.querySportPoints(requireUser(), recordIds));
    }

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
