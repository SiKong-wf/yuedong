package com.yuedong.points.controller;

import com.yuedong.common.domain.R;
import com.yuedong.points.domain.dto.SeasonFormDTO;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.service.SeasonService;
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
@RequestMapping("/admin/seasons")
@RequiredArgsConstructor
public class AdminSeasonController {

    private final SeasonService seasonService;

    @GetMapping
    public R<List<Season>> list() {
        return R.ok(seasonService.listAll());
    }

    @PostMapping
    public R<Void> create(@Valid @RequestBody SeasonFormDTO dto) {
        seasonService.createSeason(dto);
        return R.ok();
    }

    @PutMapping("/{id}/close")
    public R<Void> close(@PathVariable("id") Integer id) {
        seasonService.closeSeason(id);
        return R.ok();
    }
}
