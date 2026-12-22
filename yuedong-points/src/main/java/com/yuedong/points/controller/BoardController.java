/*
 * 赛季排行榜接口。
 * 职责：提供赛季总榜分页、我的排名、赛季列表三个只读接口。
 * 所属层：controller。
 * 被谁调用：网关 yuedong-gateway（/api/boards/** 去掉前缀后转发），前端排行榜页面。
 * 依赖：BoardService。
 */
package com.yuedong.points.controller;

import com.yuedong.common.domain.R;
import com.yuedong.points.domain.dto.BoardQuery;
import com.yuedong.points.domain.vo.BoardVO;
import com.yuedong.points.domain.vo.SeasonVO;
import com.yuedong.points.service.BoardService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 鉴权：网关把 GET {@code /api/boards/**} 配置为公开路径，未登录也可浏览榜单；
 * 已登录时网关仍会注入 {@code X-User-Id}，接口据此附带 myRank/myPoints，因此本层不做登录强校验。
 */
@RestController
@RequestMapping("/boards")
@RequiredArgsConstructor
public class BoardController {

    private final BoardService boardService;

    @GetMapping("/total")
    public R<BoardVO> total(BoardQuery query) {
        return R.ok(boardService.query(query));
    }

    @GetMapping("/total/my-rank")
    public R<BoardVO> myRank(@RequestParam(value = "seasonId", required = false) Integer seasonId) {
        return R.ok(boardService.myRank(seasonId));
    }

    @GetMapping("/seasons")
    public R<List<SeasonVO>> seasons() {
        return R.ok(boardService.seasons());
    }
}
