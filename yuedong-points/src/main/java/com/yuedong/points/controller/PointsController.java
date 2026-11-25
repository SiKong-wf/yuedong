/*
 * 用户端积分查询接口。
 * 职责：暴露「今日积分汇总」与「积分流水分页」两个只读接口。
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
 * 积分查询控制器，统一前缀 {@code /points}（对外为 {@code /api/points}）。
 *
 * <p>鉴权：需携带登录 JWT，网关校验后把用户 id 写入 {@code X-User-Id} 头，本层仅从上下文取用，
 * 不接受请求参数传入的 userId，避免越权查询他人积分；未登录由 {@link #requireUser()} 抛 401 业务异常。
 * 返回体统一为 {@code R<T>}（code/msg/data）。
 */
@RestController
@RequestMapping("/points")
@RequiredArgsConstructor
public class PointsController {

    private final PointsService pointsService;

    /**
     * GET /points/today：查询当前用户今日积分汇总（按类型分组，运动类型带日上限）。
     *
     * @return {@code R<PointsTodayVO>}
     */
    @GetMapping("/today")
    public R<PointsTodayVO> today() {
        return R.ok(pointsService.queryToday(requireUser()));
    }

    /**
     * GET /points/records/page：分页查询当前用户积分流水，支持 {@code type} 过滤，按时间倒序。
     *
     * @param query 分页参数 pageNo/pageSize 与积分类型 type
     * @return {@code R<PageDTO<PointsRecordVO>>}
     */
    @GetMapping("/records/page")
    public R<PageDTO<PointsRecordVO>> page(PointsPageQuery query) {
        return R.ok(pointsService.queryPage(requireUser(), query));
    }

    /**
     * GET /points/records/sport-points：按运动记录 id 批量查询该次运动的实际入账积分。
     *
     * @param recordIds 当前页运动记录 id，逗号分隔（如 recordIds=1,2,3）
     * @return {@code R<List<SportRecordPointsVO>>}，查不到的记录不会出现在结果中
     */
    @GetMapping("/records/sport-points")
    public R<List<SportRecordPointsVO>> sportPoints(@RequestParam("recordIds") List<Long> recordIds) {
        return R.ok(pointsService.querySportPoints(requireUser(), recordIds));
    }

    /**
     * 从网关透传的用户上下文取当前用户 id。
     *
     * @throws BizException 未登录（UNAUTHORIZED）
     */
    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
