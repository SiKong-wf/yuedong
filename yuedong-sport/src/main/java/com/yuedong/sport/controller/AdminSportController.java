package com.yuedong.sport.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.sport.domain.dto.AdminRecordPageQuery;
import com.yuedong.sport.domain.dto.AuditFormDTO;
import com.yuedong.sport.domain.dto.RuleFormDTO;
import com.yuedong.sport.domain.entity.SportPointsRule;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.service.SportService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/admin")
@RequiredArgsConstructor
public class AdminSportController {

    private final SportService sportService;

    @GetMapping("/sport/rules")
    public R<List<SportPointsRule>> rules() {
        return R.ok(sportService.listRules());
    }

    @PostMapping("/sport/rules")
    public R<Void> saveRule(@Valid @RequestBody RuleFormDTO dto) {
        sportService.saveRule(dto);
        return R.ok();
    }

    @PutMapping("/sport/rules/{id}")
    public R<Void> updateRule(@PathVariable("id") Long id,
                              @Valid @RequestBody RuleFormDTO dto) {
        sportService.updateRule(id, dto);
        return R.ok();
    }

    @GetMapping("/records/page")
    public R<PageDTO<SportRecordVO>> pageRecords(AdminRecordPageQuery query) {
        return R.ok(sportService.pageAdminRecords(query));
    }

    @PutMapping("/records/{id}/audit")
    public R<Void> audit(@PathVariable("id") Long id,
                         @Valid @RequestBody AuditFormDTO dto) {
        sportService.audit(id, dto);
        return R.ok();
    }
}
