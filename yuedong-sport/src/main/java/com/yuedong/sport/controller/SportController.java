/**
 * 文件说明：运动记录用户端接口（controller 层）。
 * 职责：运动记录提交、本人记录分页、详情与删除。
 * 被谁调用：前端经网关 /api/sport/** 访问（StripPrefix=1 后到达本类）。
 * 依赖：SportService。
 * 鉴权说明：本类接口均需登录，用户身份由网关解析 JWT 后经 X-User-Id 透传。
 */
package com.yuedong.sport.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.SportRecordFormDTO;
import com.yuedong.sport.domain.dto.SportRecordPageQuery;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.service.SportService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 数据按当前登录用户隔离。 */
@RestController
@RequestMapping("/sport")
@RequiredArgsConstructor
public class SportController {

    private final SportService sportService;

    @PostMapping("/records")
    public R<String> createRecord(@Valid @RequestBody SportRecordFormDTO dto) {
        return R.ok(sportService.createRecord(dto).toString());
    }

    @GetMapping("/records/page")
    public R<PageDTO<SportRecordVO>> pageMyRecords(SportRecordPageQuery query) {
        return R.ok(sportService.pageMyRecords(query));
    }

    /** 非本人记录按不存在处理。 */
    @GetMapping("/records/{id}")
    public R<SportRecordVO> detail(@PathVariable("id") Long id) {
        return R.ok(sportService.detail(id));
    }

    /** 物理删除并异步扣回积分。 */
    @DeleteMapping("/records/{id}")
    public R<Void> delete(@PathVariable("id") Long id) {
        sportService.deleteMyRecord(id);
        return R.ok();
    }
}
