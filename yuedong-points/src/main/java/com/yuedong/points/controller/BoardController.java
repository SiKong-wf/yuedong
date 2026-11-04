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
