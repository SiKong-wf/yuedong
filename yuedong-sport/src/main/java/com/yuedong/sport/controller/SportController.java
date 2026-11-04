package com.yuedong.sport.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.SportRecordFormDTO;
import com.yuedong.sport.domain.dto.SportRecordPageQuery;
import com.yuedong.sport.domain.entity.SportType;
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

import java.util.List;

@RestController
@RequestMapping("/sport")
@RequiredArgsConstructor
public class SportController {

    private final SportService sportService;

    @GetMapping("/types")
    public R<List<SportType>> types() {
        return R.ok(sportService.listTypes());
    }

    @GetMapping("/rules")
    public R<List<com.yuedong.sport.domain.entity.SportPointsRule>> rules() {
        return R.ok(sportService.listRules());
    }

    @PostMapping("/records")
    public R<Long> createRecord(@Valid @RequestBody SportRecordFormDTO dto) {
        return R.ok(sportService.createRecord(dto));
    }

    @GetMapping("/records/page")
    public R<PageDTO<SportRecordVO>> pageMyRecords(SportRecordPageQuery query) {
        return R.ok(sportService.pageMyRecords(query));
    }

    @GetMapping("/records/{id}")
    public R<SportRecordVO> detail(@PathVariable("id") Long id) {
        return R.ok(sportService.detail(id));
    }

    @DeleteMapping("/records/{id}")
    public R<Void> delete(@PathVariable("id") Long id) {
        sportService.deleteMyRecord(id);
        return R.ok();
    }
}
