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
