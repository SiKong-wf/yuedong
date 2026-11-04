package com.yuedong.points.controller;

import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.points.domain.dto.PointsPageQuery;
import com.yuedong.points.domain.vo.PointsRecordVO;
import com.yuedong.points.domain.vo.PointsTodayVO;
import com.yuedong.points.service.PointsService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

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

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
