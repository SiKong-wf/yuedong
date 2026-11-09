/*
 * 赛季排行榜接口。
 * 职责：提供赛季总榜分页、我的排名、赛季列表三个只读接口。
 * 所属层：controller。
 * 被谁调用：网关 yuedong-gateway（/api/boards/** 去掉前缀后转发），前端排行榜页面。
 * 依赖：BoardService、UserContext（可选，用于返回我的排名）。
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
 * 榜单控制器，统一前缀 {@code /boards}（对外为 {@code /api/boards}）。
 *
 * <p>鉴权：网关把 GET {@code /api/boards/**} 配置为公开路径，未登录也可浏览榜单；
 * 已登录时网关仍会注入 {@code X-User-Id}，接口据此附带 myRank/myPoints，因此本层不做登录强校验。
 */
@RestController
@RequestMapping("/boards")
@RequiredArgsConstructor
public class BoardController {

    private final BoardService boardService;

    /**
     * GET /boards/total：分页查询赛季总榜。
     *
     * @param query seasonId（为空取当前赛季）与 pageNo/pageSize
     * @return {@code R<BoardVO>}，登录时含我的排名与积分
     */
    @GetMapping("/total")
    public R<BoardVO> total(BoardQuery query) {
        return R.ok(boardService.query(query));
    }

    /**
     * GET /boards/total/my-rank?seasonId=：只查我的排名与积分，未登录返回空榜。
     *
     * @return {@code R<BoardVO>}，list/total/pages 为空
     */
    @GetMapping("/total/my-rank")
    public R<BoardVO> myRank(@RequestParam(value = "seasonId", required = false) Integer seasonId) {
        return R.ok(boardService.myRank(seasonId));
    }

    /**
     * GET /boards/seasons：列出全部赛季，供前端切换榜单赛季。
     *
     * @return {@code R<List<SeasonVO>>}
     */
    @GetMapping("/seasons")
    public R<List<SeasonVO>> seasons() {
        return R.ok(boardService.seasons());
    }
}
